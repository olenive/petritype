"""The runner's process layer: the command line, the stdout guard, the threads
and the loop around ``Owner``. The only part of ``petritype.runner`` that does I/O.

It mirrors the Rust runner's ``io.rs`` (petritype-rs DESIGN §19.3.2 item 3)
and keeps no protocol logic of its own: every line it writes comes from the
owner, except ``heartbeat``, which it builds from the owner's read-only views.

Command line
------------
``python -m petritype.runner [--module M ...]`` serves the protocol on stdin
and stdout until ``shutdown`` or end of file and exits 0. Each ``--module`` is
imported and its ``@petri_net`` factories are what ``describe`` lists and
``load {net, params}`` builds; with none, only the version 0 ``load {module,
function, factory_params}`` form can load anything.
``python -m petritype.runner --describe --module M ...`` prints the
``describe`` answer as one JSON line and exits 0. A ``--describe`` with no
``--module``, an unknown argument, or a module that fails to import: a message
on stderr and exit 2. ``-h``/``--help`` prints the usage and exits 0.

The heartbeat fires every 30 seconds, or every ``PETRITYPE_RUNNER_HEARTBEAT_MS``
milliseconds when that environment variable holds a positive integer (meant for
tests). It tells the state; it does not drive the net. A request
line may be 4 MiB long, without its newline, or ``PETRITYPE_RUNNER_MAX_LINE_BYTES``
bytes when that holds a positive integer.

Order at start
--------------
1. Parse the arguments (nothing imported from the user yet).
2. Take stdout for the protocol: flush ``sys.stdout``, duplicate file
   descriptor 1 (``os.dup``, so the copy is not inherited by child processes)
   and open the copy as the binary protocol stream; point descriptor 1 at
   stderr with ``os.dup2``, so C extensions and subprocesses that write to
   descriptor 1 land on stderr; and set ``sys.stdout = sys.stderr`` so a
   ``print`` does too.
3. Only then import the ``--module`` modules, so a ``print`` at import time
   already goes to stderr. ``--describe`` writes on the protocol stream too.
4. Serve.

While serving
-------------
- A **reader** thread reads stdin (descriptor 0, raw ``os.read``) and posts
  each parsed line to the owner's ``asyncio.Queue`` with
  ``loop.call_soon_threadsafe``; end of file posts ``_EOF``. A line that is not
  a request becomes a ``Malformed`` that the owner answers at once with
  ``invalid_params``, and so does a line longer than the cap, which is
  discarded up to its newline without being held (``Reading.lines``).
- The **owner loop** takes one item at a time (a request, a transition function
  that returned or a run's next turn, an abandoned function's return, end of
  file), calls ``handle``/``completed``/``function_returned``, hands the batch
  to the writer, runs each ``Launch`` as a task that posts its ``Landing`` back
  to the queue, and awaits each ``returning`` as a task that posts its
  ``Returned``.
- The **writer**, ``ProtocolStream``, owns the protocol stream. It writes one
  batch as one ``write`` of newline-terminated JSON and one flush, under a
  lock, so a heartbeat can never land inside a request's batch.
- The **heartbeat** thread wakes every period; while a net is loaded it
  writes one ``heartbeat``. It never touches the owner: after each owner call,
  on the loop, the owner loop reads the owner's
  views into an immutable ``Gauges`` and hands it to the writer with the
  batch, under the same lock; the heartbeat reads the latest ``Gauges``
  there. So a heartbeat describes exactly the state the lines already written
  describe, and it still goes out while an ``async`` transition function
  blocks the loop, which a ``call_soon_threadsafe`` round trip would not.
- ``SIGTERM`` and ``SIGINT`` count as end of file.

Exit
----
On ``shutdown``, end of file or a broken protocol stream the loop stops the
heartbeat and flushes. A transition function that has not returned is
abandoned with the process, as ``shutdown`` asks: the process ends with
``os._exit(0)``. Otherwise ``main`` returns 0.
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import json
import os
import signal
import sys
import threading
import traceback
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Iterator, NoReturn, Optional, Union

from petritype.core.characters import Characters
from petritype.core.events import PlaceKey, Port
from petritype.core.net_components import _place_words
from petritype.runner import protocol as wire
from petritype.runner.owner import Beat, Landing, Launch, Owner, Returned
from petritype.runner.protocol import Malformed, Request, Requests
from petritype.runner.registry import Registry


HEARTBEAT_ENV = "PETRITYPE_RUNNER_HEARTBEAT_MS"
DEFAULT_HEARTBEAT_S = 30.0
# The longest request line the reader takes, in bytes without its newline.
MAX_LINE_ENV = "PETRITYPE_RUNNER_MAX_LINE_BYTES"
DEFAULT_MAX_LINE_BYTES = 4 << 20

USAGE = (
    "usage: python -m petritype.runner [--module MODULE ...]\n"
    "           serve the net protocol on stdin and stdout\n"
    "       python -m petritype.runner --describe --module MODULE [--module MODULE ...]\n"
    "           print the nets the modules carry as one JSON line"
)

# How much the reader asks of stdin at a time.
READ_CHUNK = 1 << 16


# --- the command line ----------------------------------------------------------------------


class UsageError(Exception):
    """Arguments the runner does not accept; exit 2 with usage on stderr."""


@dataclass(frozen=True)
class Arguments:
    modules: tuple[str, ...] = ()
    describe: bool = False
    help: bool = False


class CommandLine:
    """Functions that read the command line."""

    @staticmethod
    def parse(argv: list[str]) -> Arguments:
        """``argv`` without the program name. ``--module NAME`` and
        ``--module=NAME`` repeat; ``--describe`` needs at least one."""
        modules: list[str] = []
        describe = False
        index = 0
        while index < len(argv):
            arg = argv[index]
            if arg in ("-h", "--help"):
                return Arguments(help=True)
            if arg == "--describe":
                describe = True
            elif arg == "--module":
                index += 1
                if index >= len(argv) or not argv[index] or argv[index].startswith("-"):
                    raise UsageError("--module needs a module name")
                modules.append(argv[index])
            elif arg.startswith("--module="):
                name = arg.removeprefix("--module=")
                if not name:
                    raise UsageError("--module needs a module name")
                modules.append(name)
            else:
                raise UsageError(f"unknown argument: {arg!r}")
            index += 1
        if describe and not modules:
            raise UsageError("--describe needs at least one --module")
        return Arguments(modules=tuple(modules), describe=describe)

    @staticmethod
    def heartbeat_period(environ: Union[dict, os._Environ]) -> float:
        """Seconds between heartbeats: ``PETRITYPE_RUNNER_HEARTBEAT_MS`` when it
        is a positive integer, else 30; no longer than a thread can wait."""
        raw = environ.get(HEARTBEAT_ENV, "").strip()
        try:
            ms = CommandLine._whole_number(raw)
        except ValueError:
            return DEFAULT_HEARTBEAT_S
        if ms <= 0:
            return DEFAULT_HEARTBEAT_S
        return threading.TIMEOUT_MAX if ms >= threading.TIMEOUT_MAX * 1000 else ms / 1000.0

    @staticmethod
    def _whole_number(text: str) -> int:
        """``text`` as a whole number, in the digits 0 to 9; ``ValueError`` for any other."""
        if not text.isascii():
            raise ValueError(f"{text!r} is no whole number")
        return int(text)

    @staticmethod
    def max_line_bytes(environ: Union[dict, os._Environ]) -> int:
        """The longest request line taken, in bytes without its newline:
        ``PETRITYPE_RUNNER_MAX_LINE_BYTES`` when it is a positive integer, else
        4 MiB."""
        raw = environ.get(MAX_LINE_ENV, "").strip()
        try:
            limit = CommandLine._whole_number(raw)
        except ValueError:
            return DEFAULT_MAX_LINE_BYTES
        return limit if limit > 0 else DEFAULT_MAX_LINE_BYTES


# --- reading -------------------------------------------------------------------------------


@dataclass(frozen=True)
class TooLong:
    """A line longer than the reader takes (``Reading.lines``), discarded unread:
    ``limit`` is the cap it passed."""

    limit: int


class Reading:
    """Functions that turn stdin bytes into requests."""

    @staticmethod
    def lines(
        read: Callable[[int], bytes], max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
    ) -> Iterator[Union[bytes, TooLong]]:
        """The lines (without ``\\n``) of whatever ``read`` returns until it
        returns ``b""``; a last line without a newline counts. Each byte is
        scanned once, so a long line costs no more than its length.

        A line longer than ``max_line_bytes`` is a ``TooLong``
        in its place: as soon as it passes the cap what was read of it is let go,
        and the rest is skipped up to its newline unheld, so the reader never holds
        more than the cap and one chunk. The lines after it are read as ever."""
        pending = bytearray()
        scanned = 0
        skipping = False
        while True:
            chunk = read(READ_CHUNK)
            if not chunk:
                if skipping:
                    yield TooLong(max_line_bytes)
                elif pending:
                    yield bytes(pending)
                return
            if skipping:
                end = chunk.find(b"\n")
                if end < 0:
                    continue
                skipping = False
                yield TooLong(max_line_bytes)
                chunk = chunk[end + 1:]
            pending += chunk
            while (end := pending.find(b"\n", scanned)) >= 0:
                yield bytes(pending[:end]) if end <= max_line_bytes else TooLong(max_line_bytes)
                del pending[:end + 1]
                scanned = 0
            scanned = len(pending)
            if scanned > max_line_bytes:
                pending, scanned, skipping = bytearray(), 0, True

    @staticmethod
    def parse(raw: Union[bytes, TooLong]) -> Optional[Union[Request, Malformed]]:
        """One line as a request, a ``Malformed`` for the owner to refuse, or
        ``None`` for a blank line (ignored). A line too long to read
        (``TooLong``) is a ``Malformed`` with no ``id``, since none could be read. One that
        holds a number of more digits than Python reads (``sys.get_int_max_str_digits``) is a
        ``Malformed`` that says so, with its ``id`` where it gives one, the number not read."""
        if isinstance(raw, TooLong):
            return Malformed(
                "", f"a request line is at most {raw.limit} bytes long; a longer one was discarded unread",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return Malformed("", "a request line must be UTF-8")
        if not text.strip():
            return None
        too_long: list[int] = []  # how many digits each number has that is too long to read
        try:
            try:
                value = json.loads(text, parse_constant=Reading._no_constant)
            except json.JSONDecodeError:
                raise
            except ValueError:  # a number Python does not read, or a word that is not JSON: read on past the first
                value = json.loads(
                    text, parse_constant=Reading._no_constant, parse_int=functools.partial(Reading._whole, too_long),
                )
        except ValueError as error:
            return Malformed("", f"a request line must be JSON: {error}")
        except RecursionError:
            return Malformed("", "a request line is nested too deep to be read")
        if too_long:
            return Malformed(
                Requests.id_of(value), f"a request holds a number too long to read, of {too_long[0]} digits: a whole number "
                f"of at most {sys.get_int_max_str_digits()} is read",
            )
        return Requests.parse(value)

    @staticmethod
    def _whole(too_long: list[int], text: str) -> Optional[int]:
        """The whole number ``text`` spells, or, of more digits than Python reads, ``None``, and how
        many it has added to ``too_long``: to read it would cost time that grows with the square
        of its length."""
        digits, most = len(text.lstrip("-")), sys.get_int_max_str_digits()
        if most and digits > most:
            too_long.append(digits)
            return None
        return int(text)

    @staticmethod
    def _no_constant(word: str) -> NoReturn:
        """``NaN``, ``Infinity`` or ``-Infinity``, which Python's ``json`` reads and JSON has not."""
        raise ValueError(f"{word} is not JSON")


# --- writing -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Gauges:
    """What a heartbeat reports, read off the owner on the loop after each call."""

    loaded: bool = False
    marking_stamp: int = 0
    running: bool = False
    running_stamp: int = 0
    beat: Optional[Beat] = None

    @classmethod
    def of(cls, owner: Owner) -> "Gauges":
        return cls(owner.loaded, owner.marking_stamp, owner.running, owner.running_stamp, owner.beat)

    def heartbeat(self) -> Optional[dict]:
        """The ``heartbeat`` line, or ``None`` when no net is loaded: the firings
        reserved, between tries and in flight in the loaded net's tree, the abandoned functions that
        make it refuse launches, and the firing launched earliest (PROTOCOL.md §7.2)."""
        if not self.loaded:
            return None
        beat = self.beat if self.beat is not None else Beat()
        return wire.Heartbeat(
            reserved=beat.reserved, between_tries=beat.between_tries, in_flight=beat.in_flight,
            abandoned=beat.abandoned, longest=beat.longest,
            marking_stamp=self.marking_stamp, running=self.running, running_stamp=self.running_stamp,
        ).line()


class Frames:
    """Functions that encode lines."""

    @staticmethod
    def encode(lines: list[dict]) -> bytes:
        """One JSON object per line, UTF-8, each ending in ``\\n``. ``json.dumps``
        without ``indent`` escapes every newline inside a string, so none can
        appear inside an object."""
        return b"".join(
            (json.dumps(line, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8") for line in lines
        )

    @staticmethod
    def errors_escaped(value: Any) -> Any:
        """A copy of ``value``, a line or a part of one, with half a character written out
        (``Characters.escaped``) in the text of each error it tells, ``error`` or
        ``message`` at any depth: a function may raise an error with such a text, and a
        failure is told whatever its text is."""
        if isinstance(value, list):
            return [Frames.errors_escaped(each) for each in value]
        if not isinstance(value, dict):
            return value
        return {
            key: Characters.escaped(each) if key in ("error", "message") and isinstance(each, str)
            else Frames.errors_escaped(each)
            for key, each in value.items()
        }

    @staticmethod
    def half_in(line: dict) -> str:
        """What of ``line`` holds half a character, to go after the error UTF-8 gives, the
        way a line that will not encode is told: a token by its id, its place and, where the
        line names one, the net inside, with the path within it; else the path in the line.
        A landing judges no text, so a transition function may have made it, or a key
        function, a token's ``fill`` or its ``repr``."""
        found = Characters.half_at(line)
        if found is None:
            return ""
        steps, _text = found
        place: Optional[PlaceKey] = None
        token, within, net = None, steps, ""
        item: Any = line
        for at, step in enumerate(steps):
            before = steps[at - 1] if at else None
            if before == "places" and isinstance(item, dict) and isinstance(step, str):
                place = step  # a marking's places, and a subnet place's ports, are by name
            elif before == "ports" and isinstance(place, str) and isinstance(step, str):
                place = Port(place, step)
            if isinstance(item, dict):
                if isinstance(item.get("place"), str):
                    place = Port(item["place"], item["port"]) if isinstance(item.get("port"), str) else item["place"]
                if isinstance(item.get("nested_id"), str):
                    net = f", in the net with nested_id {item['nested_id']},"
                if at and isinstance(item.get("id"), str):  # the first ``id`` is the request's
                    token, within = item["id"], steps[at:]
            item = item[step]
        if token is None or place is None:
            return f"; half a character stands at {Characters.path_words(steps)}"
        return f"; token {token!r} of {_place_words(place)}{net} holds half a character at {Characters.path_words(within)}"


class ProtocolStream:
    """The one writer of the protocol stream. ``write`` takes a whole batch;
    ``heartbeat`` writes one line from the latest ``Gauges``. Both hold the
    lock, so lines never interleave."""

    def __init__(self, stream: BinaryIO):
        self._stream = stream
        self._lock = threading.Lock()
        self._gauges = Gauges()
        self.broken = False

    def write(self, lines: list[dict], gauges: Optional[Gauges] = None) -> bool:
        """Write ``lines`` with one write and one flush, then record ``gauges``.
        False once the stream is broken (the host has gone).

        An error's text that holds half a character is written with that half escaped
        (``Frames.errors_escaped``). A line that will not encode as JSON for anything
        else (``Frames.encode`` refuses a NaN or an infinity, and anything ``json`` cannot write, nested too deep say) costs that line and not the
        process: an answer is written as an ``internal`` error to its request, and
        a notification is left out, which a host meets as a gap in the stamp
        (PROTOCOL.md §4) if it moved one. Either is reported on stderr. The owner
        keeps such values off its lines; this is for the one it missed."""
        try:
            data = Frames.encode(lines) if lines else b""
        except (TypeError, ValueError, RecursionError):
            data = b"".join(ProtocolStream._encoded(line) for line in lines)
        with self._lock:
            if gauges is not None:
                self._gauges = gauges
            return self._put(data)

    @staticmethod
    def _encoded(line: dict) -> bytes:
        """One line's bytes, its errors' texts escaped where they must be
        (``Frames.errors_escaped``), or what stands in for a line that will not encode."""
        try:
            try:
                return Frames.encode([line])
            except UnicodeEncodeError:
                line = Frames.errors_escaped(line)
                return Frames.encode([line])
        except (TypeError, ValueError, RecursionError) as failure:
            error = f"{failure}{Frames.half_in(line) if isinstance(failure, UnicodeEncodeError) else ''}"
            request_id = line.get("id") if isinstance(line, dict) else None
            if isinstance(request_id, str) and ("result" in line or "error" in line):
                print(f"petritype.runner: the answer to request {request_id!r} is not JSON ({error}); "
                      f"answered with an internal error", file=sys.stderr, flush=True)
                return Frames.encode([wire.Lines.error(
                    request_id, wire.ErrorCode.INTERNAL, f"the answer could not be written as JSON: {error}",
                )])
            method = line.get("method") if isinstance(line, dict) else None
            print(f"petritype.runner: a {method!r} notification is not JSON ({error}); left out",
                  file=sys.stderr, flush=True)
            return b""

    def heartbeat(self) -> bool:
        with self._lock:
            line = self._gauges.heartbeat()
            return self._put(Frames.encode([line])) if line is not None else not self.broken

    def flush(self) -> None:
        with self._lock:
            self._put(b"")

    def _put(self, data: bytes) -> bool:
        if self.broken:
            return False
        try:
            if data:
                self._stream.write(data)
            self._stream.flush()
        except (OSError, ValueError):  # a closed pipe, or a closed file
            self.broken = True
        return not self.broken


# --- the process ---------------------------------------------------------------------------


# Queue items besides requests and landings.
_EOF = object()


class StdoutGuard:
    """Functions that take stdout for the protocol."""

    @staticmethod
    def take() -> BinaryIO:
        """The real stdout as a binary stream for the protocol; afterwards
        descriptor 1 and ``sys.stdout`` are stderr. Where stdout has no
        descriptor (an embedding host), only ``sys.stdout`` is swapped."""
        try:
            sys.stdout.flush()
        except (OSError, ValueError, AttributeError):
            pass
        try:
            stdout_fd = sys.stdout.fileno()
            stderr_fd = sys.stderr.fileno()
        except (OSError, ValueError, AttributeError):
            stream = sys.stdout.buffer
        else:
            protocol_fd = os.dup(stdout_fd)  # not inheritable: children never see it
            os.dup2(stderr_fd, 1)
            stream = os.fdopen(protocol_fd, "wb")
        sys.stdout = sys.stderr
        return stream


class Process:
    """Functions that run the process."""

    @staticmethod
    def import_modules(names: tuple[str, ...]) -> Registry:
        modules = [importlib.import_module(name) for name in names]
        return Registry.from_modules(modules)

    @staticmethod
    async def serve(
        registry: Registry, stream: ProtocolStream, stdin_fd: int, period: float,
        max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
    ) -> bool:
        """Serve until ``shutdown``, end of file, a signal or a broken stream,
        taking request lines of up to ``max_line_bytes``. True when a firing was
        still in flight at the end."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        owner = Owner(registry)
        stopping = threading.Event()
        tasks: set[asyncio.Task] = set()

        def post(item: Any) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:  # the loop has closed: the process is ending
                pass

        def read() -> None:
            try:
                for raw in Reading.lines(lambda size: os.read(stdin_fd, size), max_line_bytes):
                    item = Reading.parse(raw)
                    if item is not None:
                        post(item)
            except OSError as error:
                print(f"petritype.runner: reading stdin: {error}", file=sys.stderr)
            post(_EOF)

        def beat() -> None:
            while not stopping.wait(period):
                stream.heartbeat()

        async def fly(launch: Launch) -> None:
            landing = await launch.coroutine
            queue.put_nowait(landing)

        async def wait(returning) -> None:
            queue.put_nowait(await returning)

        threading.Thread(target=read, name="petritype-runner-reader", daemon=True).start()
        threading.Thread(target=beat, name="petritype-runner-heartbeat", daemon=True).start()
        handled = []
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, queue.put_nowait, _EOF)
                handled.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):  # not on this platform
                pass
        try:
            while True:
                item = await queue.get()
                if item is _EOF:
                    break
                if isinstance(item, Landing):
                    out = await owner.completed(item)
                elif isinstance(item, Returned):
                    out = await owner.function_returned(item)
                else:
                    out = await owner.handle(item)
                if not stream.write(out.lines, Gauges.of(owner)):
                    for waiting in (*(launch.coroutine for launch in out.launches), *out.returning):
                        waiting.close()  # the host has gone: nothing will await it
                    break
                for launch in out.launches:
                    task = loop.create_task(fly(launch))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                for returning in out.returning:
                    task = loop.create_task(wait(returning))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                if out.exit:
                    break
        finally:
            stopping.set()
            for sig in handled:
                loop.remove_signal_handler(sig)
            stream.flush()
        return owner.airborne


    @staticmethod
    async def run(
        registry: Registry, stream: ProtocolStream, period: float, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
    ) -> None:
        """``serve`` on stdin, then abandon a transition function that
        has not returned: leaving ``asyncio.run`` normally would wait for
        its executor thread."""
        if await Process.serve(registry, stream, 0, period, max_line_bytes):
            sys.stderr.flush()
            os._exit(0)


def main(argv: Optional[list[str]] = None) -> int:
    """The whole of ``python -m petritype.runner`` (see the module docstring)."""
    try:
        arguments = CommandLine.parse(sys.argv[1:] if argv is None else argv)
    except UsageError as error:
        print(f"petritype.runner: {error}\n{USAGE}", file=sys.stderr)
        return 2
    if arguments.help:
        print(USAGE)
        return 0
    stream = ProtocolStream(StdoutGuard.take())
    try:
        registry = Process.import_modules(arguments.modules)
    except Exception as error:
        traceback.print_exc()
        print(f"petritype.runner: cannot import the --module modules: {type(error).__name__}: {error}",
              file=sys.stderr)
        return 2
    if arguments.describe:
        return 0 if stream.write([registry.describe().wire()]) else 1
    period = CommandLine.heartbeat_period(os.environ)
    asyncio.run(Process.run(registry, stream, period, CommandLine.max_line_bytes(os.environ)))
    return 0
