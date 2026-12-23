"""Each Python sample in ``README.md`` that is meant to run is run, and does what the
comments beside its last lines say.

A sample's fence says after ``python`` how it is read:

- ``whole``: it runs as it stands, with the names in ``GIVEN`` for its section;
- ``continues``: it runs after the sample before it, with the names that one left;
- ``fragment: <reason>``: it is shown, not run, for the reason given. It is still
  read as Python. A reason holds no backtick, which Markdown allows in no fence.

``GIVEN`` holds what a sample leaves to its reader: functions, types and nets of the
reader's own, never a name of the library, which a sample imports itself. A sample that
defines a test has the test called. What a ``print`` shows is what the comment after it
begins with, and a sample whose last line has the name of an error as its comment ends
with that error. A sample that never ends is stopped after ``MOST_SECONDS``."""

import ast
import asyncio
import inspect
import re
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from types import CodeType, ModuleType, SimpleNamespace
from typing import Any, Callable, Iterator, NamedTuple, Optional

import pytest
from pydantic import BaseModel

import petritype
from petritype import Arcs, NetOperations, Place, Transition

DOCUMENT = Path(__file__).resolve().parent.parent / "README.md"
FENCE = re.compile(r"^ *```python *([^\n]*)\n(.*?)^ *```$", flags=re.M | re.S)
WHOLE, CONTINUES, FRAGMENT = "whole", "continues", re.compile(r"fragment: [^\s`][^`]*")
MOST_SECONDS = 5.0


class Sample(NamedTuple):
    section: str
    line: int
    mark: str
    text: str


def samples_of(document: str) -> list[Sample]:
    """The Python samples of a document, in order, each with the heading it is under."""
    return [
        Sample(
            section=re.findall(r"^#+ (.*)$", document[:found.start()], flags=re.M)[-1],
            line=document[:found.start()].count("\n") + 1, mark=found[1].strip(), text=found[2],
        )
        for found in FENCE.finditer(document)
    ]


def to_run(samples: list[Sample], at: int) -> list[Sample]:
    """The sample at ``at`` after those it continues; none for a fragment."""
    mark = samples[at].mark
    if FRAGMENT.fullmatch(mark):
        return []
    if mark == WHOLE:
        return [samples[at]]
    assert mark == CONTINUES, (
        f"say after ```python that the sample at line {samples[at].line} is `whole`, `continues` or "
        f"`fragment: <reason>`, not {mark!r}"
    )
    before = to_run(samples, at - 1) if at else []
    assert before, f"the sample at line {samples[at].line} continues one that is not run"
    return [*before, samples[at]]


SAMPLES = samples_of(DOCUMENT.read_text(encoding="utf-8"))


# --- What the samples leave to their reader -----------------------------------------------------


class Order(BaseModel):
    item: str = "Lamp"


class Promotion(BaseModel):
    name: str = "Spring"


def cook(eggs: list[str], staff: list[str]) -> str:
    return f"omelette of {len(eggs)}"


def classify(item: str) -> SimpleNamespace:
    return SimpleNamespace(score=0.5)


def charge_card(order: str) -> str:
    raise ValueError("card declined")


def numbers_to_double() -> petritype.Net:
    return NetOperations.build([
        Place("Input", int, [1, 2, 3]),
        Transition("Double", lambda x: x * 2, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("d", "Output")]),
        Place("Output", int),
    ])


def orders_to_charge() -> petritype.Net:
    return NetOperations.build([
        Place("Orders", str, ["lamp"]),
        Transition("Charge Card", charge_card, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("receipt", "Receipts")]),
        Place("Receipts", str),
    ])


def net_with(port: str) -> petritype.Net:
    return NetOperations.build([Place(port, str, port=True)])


GIVEN: dict[str, Callable[[], dict[str, Any]]] = {
    "Arcs": lambda: {"cook": cook},
    "What a transition function returns": lambda: {
        "Order": Order, "Promotion": Promotion, "classify": classify,
        "saving": lambda promotion, order: 1.0, "applies": lambda promotion, order: True,
        "receipt": lambda order, savings: order.item,
    },
    "Launching and landing": lambda: {"net": numbers_to_double()},
    "Failure and tries": lambda: {"net": orders_to_charge()},
    "Nets inside nets": lambda: {
        "cabin": net_with("Door"), "level_1": net_with("Lobby"), "moves": lambda hero: petritype.PassOn(hero),
    },
    "Declaring a net": lambda: {
        "car": lambda name: name, "REASONS": ("parade", "repair"), "build_traffic_light": numbers_to_double,
    },
    "Runtime — observable, interactive nets": lambda: {
        "net": numbers_to_double(), "render": lambda event, path, net: None,
    },
}


@pytest.fixture
def data_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stand-in for ``pandas``, which no extra brings: a class pydantic has no schema for."""
    pandas = ModuleType("pandas")
    vars(pandas)["DataFrame"] = type("DataFrame", (), {})
    monkeypatch.setitem(sys.modules, "pandas", pandas)


# --- Running a sample ----------------------------------------------------------------------------


@contextmanager
def ended_within(seconds: float) -> Iterator[None]:
    """Stops what runs inside once ``seconds`` have passed, wherever it waits."""
    def stop(signum: int, frame: object) -> None:
        raise TimeoutError(f"the sample had not ended after {seconds} seconds")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def compiled(sample: Sample) -> CodeType:
    """The sample's code, its lines those of the document, ``await`` allowed outside a function."""
    return compile(
        "\n" * sample.line + sample.text, str(DOCUMENT), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True,
    )


def run(samples: list[Sample], names: dict[str, Any], seconds: float = MOST_SECONDS) -> None:
    """Runs the samples one after another in the same names, and calls each test they define.
    Those that ``await`` outside a function share one event loop."""
    codes = [compiled(sample) for sample in samples]

    async def one_after_another() -> None:
        for code in codes:
            waited_for = eval(code, names)
            if waited_for is not None:
                await waited_for

    with ended_within(seconds):
        if any(code.co_flags & inspect.CO_COROUTINE for code in codes):
            asyncio.run(one_after_another())
        else:
            for code in codes:
                exec(code, names)
        for name in [name for name in names if name.startswith("test_")]:
            names[name]()


def error_at_the_end(sample: Sample) -> Optional[type[Exception]]:
    """The library's error that the comment on the sample's last line names."""
    named = re.search(r"# (\w+Error)$", sample.text.rstrip())
    return getattr(petritype, named[1]) if named else None


def shown(sample: Sample) -> list[str]:
    """The comment after each ``print`` that starts a line."""
    return re.findall(r"^print\(.*\) *# (.*)$", sample.text, flags=re.M)


@pytest.mark.parametrize("at", [
    pytest.param(at, id=f"line {sample.line}, {sample.section}") for at, sample in enumerate(SAMPLES)
])
def test_a_sample_does_what_it_says(at: int, data_frames: None, capsys: pytest.CaptureFixture[str]):
    running = to_run(SAMPLES, at)
    if not running:
        compiled(SAMPLES[at])
        pytest.skip(SAMPLES[at].mark)
    given = GIVEN.get(running[0].section, dict)()
    names = {"__name__": "__main__", **given}
    expected = error_at_the_end(running[-1])
    if expected is None:
        run(running, names)
    else:
        with pytest.raises(expected) as raised:
            run(running, names)
        last = running[-1]
        lines = [entry.lineno + 1 for entry in raised.traceback if str(entry.path) == str(DOCUMENT)]
        assert lines == [last.line + len(last.text.rstrip().splitlines())], "an earlier line raised it"
    output = capsys.readouterr().out.splitlines()
    comments = [comment for sample in running for comment in shown(sample)]
    assert len(output) == len(comments)
    assert all(comment.startswith(line) for line, comment in zip(output, comments)), (output, comments)


# --- The marks and what is given -----------------------------------------------------------------


def test_every_python_sample_is_found():
    assert len(SAMPLES) == len(re.findall(r"^ *```python", DOCUMENT.read_text(encoding="utf-8"), flags=re.M)) > 10


def test_what_is_given_is_the_readers_own_and_a_sample_uses_it():
    ran = {sample.section: "" for at, sample in enumerate(SAMPLES) if to_run(SAMPLES, at)}
    for sample in SAMPLES:
        if sample.section in ran:
            ran[sample.section] += sample.text
    for section, given in GIVEN.items():
        assert section in ran, f"no sample that runs is under {section!r}"
        used = {node.id for node in ast.walk(ast.parse(ran[section], mode="exec")) if isinstance(node, ast.Name)}
        for name in given():
            assert not hasattr(petritype, name), f"{name} is the library's: the sample imports it"
            assert name in used, f"no sample under {section!r} uses {name}"


def a_sample(mark: str, text: str = "x = 1\n") -> str:
    return f"## Heading\n\n```python {mark}\n{text}```\n"


@pytest.mark.parametrize("mark", ["", "fragment", "fragment:", "fragment: `...`", "partial", "whole, mostly"])
def test_a_sample_with_no_mark_or_another_is_refused(mark: str):
    with pytest.raises(AssertionError, match="say after ```python"):
        to_run(samples_of(a_sample(mark)), 0)


def test_a_sample_continues_only_one_that_runs():
    kept = samples_of(a_sample("whole") + a_sample("continues", "y = x\n") + a_sample("continues", "z = y\n"))
    names: dict[str, Any] = {}
    run(to_run(kept, 2), names)
    assert names["z"] == 1
    for document in (a_sample("continues"), a_sample("fragment: half of it") + a_sample("continues")):
        samples = samples_of(document)
        with pytest.raises(AssertionError, match="continues one that is not run"):
            to_run(samples, len(samples) - 1)


@pytest.mark.parametrize("text", [
    "import asyncio\nawait asyncio.Event().wait()\n",
    "import asyncio\nasyncio.run(asyncio.Event().wait())\n",
    "import threading\nthreading.Event().wait()\n",
], ids=["awaits", "runs a loop", "blocks"])
def test_a_sample_that_never_ends_is_stopped(text: str):
    with pytest.raises(TimeoutError, match="had not ended"):
        run(samples_of(a_sample("whole", text)), {}, seconds=0.05)
