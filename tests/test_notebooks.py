"""Tests that run the marimo example notebooks.

Three tiers, all gated behind the ``notebooks`` marker (deselected by default — run with
``pytest -m notebooks``). They require the project's ``examples`` extra to be installed
(``uv sync --extra examples``), which provides marimo, rustworkx and matplotlib.

* **Smoke** (every marimo notebook): run it headlessly via ``marimo export html`` and assert
  it executes without error and produces at least one rendered plot. This proves the notebook
  loads, builds, and draws its initial figure — but because the interactive notebooks only
  fire on button clicks or a timer, a headless export renders just the first frame.

* **Execution** (the finite live-firing notebooks): pull the notebook's own ``build_net`` /
  ``fire_one`` / ``session`` out of ``app.run()`` and drive the real net from its initial
  state to completion, asserting it fires exactly its expected number of transitions and that
  a valid PNG plot is recorded for the initial state and for every fired step. The counts are
  exact because a deadlock is indistinguishable from normal completion from outside (both are
  just "nothing enabled"), so "it terminated" alone would let a net that stalls halfway pass.

* **Input** (the parcel sorter, which has no last state to drive to, and the traffic
  monitor): what their input writes, applied by the ``Runner`` at the net's ports, and what
  the net does with it.
"""

from __future__ import annotations

import asyncio
import datetime
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from petritype import ControlSpec, NetOperations, NotEnabledError, Runner
from firing_helpers import land_in_flight, run_one

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"

# 8-byte PNG signature; every rendered figure should start with it.
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _marimo_notebooks() -> list[Path]:
    """Every marimo notebook under examples/ (auto-discovers ones added later)."""
    return [
        path for path in sorted(EXAMPLES_DIR.rglob("*.py"))
        if "marimo.App(" in path.read_text(encoding="utf-8")
    ]


# Finite notebooks built on the live-firing template (Step / Repeat Step / ...), each paired
# with the exact number of transitions it fires from its initial marking to its terminal
# state. The counts are deterministic (fixed initial tokens, sequential firing), so a
# mismatch means the example's behaviour changed: fewer steps and it stalled early, more and
# it gained a cycle — either way, worth a look before updating the number.
# (rooms is user-driven, so it is smoke-tested only.
# The parcel sorter is user-driven: what its input does is tested below, as is the traffic
# monitor's.)
_FIRING_NOTEBOOKS = [
    (EXAMPLES_DIR / "illustrations" / "hypothetical_web_scrape.py", 10),
    (EXAMPLES_DIR / "time_series_stats" / "stats_net.py", 5),
    (EXAMPLES_DIR / "toy" / "match_up_tokens" / "01_match_lengths.py", 3),
    (EXAMPLES_DIR / "special_cases" / "returning_empty_list.py", 8),
    # Nets as tokens: the transit city stepped from its seed until all seven passengers have
    # arrived (the vehicles never stop, so the notebook's fire_one stops on the passengers).
    (EXAMPLES_DIR / "tokens_as_nets" / "transit_journey.py", 45),
    # Subnet places: three heroes through two levels built from one template, nine firings
    # each (Enter, Walk In, Fight and Win in level 1, Climb, Walk In, Fight and Win in level
    # 2, Leave), until the world is at rest. Its run is pinned in tests/test_subnet_places.py.
    (EXAMPLES_DIR / "subnet_places" / "levels_journey.py", 27),
    # Groups: a hiker's day, three concerns drawn as frames around one shared store of
    # energy: Walk, Eat, Walk, Walk, Rest, Rest, Walk, the guards leaving one transition
    # enabled at a time. Its ending is pinned in tests/test_groups.py.
    (EXAMPLES_DIR / "groups" / "hike_day.py", 7),
    # Arcs on empty places: the shop's example day, each delivery coming in when nothing is
    # enabled (Price Order with no promotion running, then with three, two of which apply).
    # Its receipts are pinned in tests/test_empty_place_arcs.py.
    (EXAMPLES_DIR / "arcs_on_empty_places" / "shop_day.py", 2),
    # The traffic light's schedule of arrivals: Change to green with nobody waiting, Change to
    # amber, Change to red with Car 1 and Car 2 waiting, Change to green, Go taking both, Go
    # taking Car 3 straight through on green. The light never stops, so the notebook's
    # fire_one stops once every car has passed.
    (EXAMPLES_DIR / "arcs_on_empty_places" / "traffic_light_junction.py", 6),
    # The traffic monitor's half-hour watch on its simulated clock: six runs of five minutes,
    # each through the sample due at its end, until the clock reads 09:30.
    (EXAMPLES_DIR / "toy" / "interactive_traffic_monitor_notebook.py", 6),
]

# Where the ending is the point of the example, pin the terminal marking as well: the right
# number of steps could still leave tokens in the wrong places.
_EXPECTED_TERMINAL_MARKINGS = {
    "returning_empty_list.py": {
        "Input Number": [],
        "Integer Lists": [],
        "Final Output": [100, 100, 101, 100, 101, 102],
    },
    # The light left green by Go's read, every car past it in the order it went, and no hold.
    "traffic_light_junction.py": {
        "Light": ["green"],
        "Waiting": [],
        "Passed": ["Car 1", "Car 2", "Car 3"],
        "Holds": [],
    },
}


def _notebook_id(path: Path) -> str:
    return str(path.relative_to(EXAMPLES_DIR))


def _load_notebook(path: Path):
    """Import a notebook by file path (names start with digits, so not importable by name)."""
    # Marimo puts a notebook's own directory on sys.path at runtime, so notebooks import
    # sibling domain modules by bare name (e.g. `from hypothetical_time_series import ...`).
    # app.run() here doesn't replicate that, so mirror it for the sibling import to resolve.
    parent = str(path.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    spec = importlib.util.spec_from_file_location(f"_nb_{abs(hash(str(path)))}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.notebooks
@pytest.mark.parametrize("notebook", _marimo_notebooks(), ids=_notebook_id)
def test_notebook_runs_and_renders(notebook: Path, tmp_path: Path) -> None:
    """Headlessly execute the whole notebook and confirm it renders a plot without error."""
    out_html = tmp_path / "out.html"
    result = subprocess.run(
        [sys.executable, "-m", "marimo", "export", "html", str(notebook), "-o", str(out_html)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"{notebook.name} failed to execute headlessly:\n{result.stdout}\n{result.stderr}"
    )
    assert out_html.exists(), f"{notebook.name}: no HTML output produced"
    assert "data:image/png" in out_html.read_text(encoding="utf-8"), (
        f"{notebook.name}: ran but rendered no plot"
    )


@pytest.mark.notebooks
@pytest.mark.parametrize(
    ("notebook", "expected_steps"),
    _FIRING_NOTEBOOKS,
    ids=[_notebook_id(notebook) for notebook, _ in _FIRING_NOTEBOOKS],
)
def test_notebook_fires_to_completion(notebook: Path, expected_steps: int) -> None:
    """Drive the notebook's own net from its first state to its last, checking plots."""
    module = _load_notebook(notebook)
    _outputs, defs = module.app.run()

    assert {"session", "fire_one"} <= set(defs), (
        f"{notebook.name}: expected live-firing template (session + fire_one)"
    )
    session = defs["session"]
    fire_one = defs["fire_one"]

    # The initial state must already have a rendered plot.
    assert session["history"], f"{notebook.name}: no initial frame recorded"
    assert session["history"][0][1].startswith(_PNG_MAGIC), (
        f"{notebook.name}: initial frame is not a valid PNG"
    )

    frames_before = len(session["history"])
    steps = 0
    for _ in range(1000):
        if not asyncio.run(fire_one(session)):
            break
        steps += 1
    else:
        pytest.fail(f"{notebook.name}: did not reach a terminal state within 1000 steps")

    assert steps == expected_steps, (
        f"{notebook.name}: fired {steps} transitions before the terminal state, "
        f"expected exactly {expected_steps}"
    )
    expected_marking = _EXPECTED_TERMINAL_MARKINGS.get(notebook.name)
    if expected_marking is not None:
        marking = {place.name: place.tokens for place in session["net"].places}
        assert marking == expected_marking, (
            f"{notebook.name}: terminal marking diverged from the pinned expectation"
        )
    # One plot recorded per successfully fired step.
    assert len(session["history"]) == frames_before + steps, (
        f"{notebook.name}: expected {steps} new frames, got {len(session['history']) - frames_before}"
    )
    assert session["history"][-1][1].startswith(_PNG_MAGIC), (
        f"{notebook.name}: final frame is not a valid PNG"
    )


@pytest.mark.notebooks
def test_the_parcel_sorters_controls_write_its_ports() -> None:
    """The sorter's control-map, each command put on the inbox as the program's own so that
    the net's rule on ports judges it (a control the notebook presses is applied as the net's
    own, which that rule does not check): parcels go in, wait while the sorter is switched
    off, are sorted by a step of the timer and by Sort one, which is refused with the
    reason while the sorter is off, and are cleared."""
    module = _load_notebook(EXAMPLES_DIR / "interactive" / "parcel_sorter.py")
    _outputs, defs = module.app.run()
    control_map, ctx = defs["control_map"], defs["session"]["ctx"]
    ctx.strict = True

    def press(name: str, value: object = True) -> int:
        ctx.inbox.put_nowait(ControlSpec.command(control_map[name], value, ctx.net))
        return Runner.drain_inbox(ctx)

    def ids(place: str) -> list[int]:
        return [parcel.id for parcel in ctx.net.place(place).tokens]

    assert [press("add") for _ in range(3)] == [1, 1, 1] and ids("Inbox") == [1, 2, 3]
    assert press("sorter", False) == 1
    assert asyncio.run(run_one(ctx)) == 0, "switched off, Sort does not fire"
    with pytest.raises(NotEnabledError, match="switched off"):
        press("sort")
    assert press("sorter", True) == 1
    assert asyncio.run(run_one(ctx)) == 1 and press("sort") == 1, "Sort one launches"
    asyncio.run(land_in_flight(ctx.net))
    assert (ids("Inbox"), ids("Sorted")) == ([3], [1, 2])
    assert press("clear") == 1 and (ids("Inbox"), ids("Sorted")) == ([3], [])


@pytest.mark.notebooks
def test_the_junction_holds_the_light_and_lets_it_go_each_a_state_of_its_own() -> None:
    """The junction's Hold and Release: ``Hold`` reserved, so a step changes nothing, then
    launched with the reason chosen, each recorded as a frame; a second hold, and a release
    with nothing held, answered with a note and no frame."""
    module = _load_notebook(EXAMPLES_DIR / "arcs_on_empty_places" / "traffic_light_junction.py")
    _outputs, defs = module.app.run()
    session, hold_one, release_one, fire_one = (defs[name] for name in ("session", "hold_one", "release_one", "fire_one"))
    frames = len(session["history"])
    assert asyncio.run(release_one(session, "parade")) == "Nothing is held: Hold first."
    assert asyncio.run(hold_one(session)) is None
    assert asyncio.run(hold_one(session)) == "The light is held already: release it first."
    assert asyncio.run(fire_one(session, keep_going=True)) == 0, "Change waits for the light Hold reads"
    assert asyncio.run(release_one(session, "ambulance")) is None
    assert [caption for caption, _png, _width in session["history"][frames:]] == [
        "Hold reserved: an officer holds the light at red, and Change waits for it",
        "Hold launched for the ambulance, landing with the note 'held for the ambulance': "
        "'held at red for the ambulance' is noted, and the light may change",
    ]
    assert session["net"].place("Holds").tokens == ["held at red for the ambulance"]
    assert asyncio.run(fire_one(session, keep_going=True)) == 1, "the light is free again"


@pytest.mark.notebooks
def test_the_traffic_monitor_samples_when_due_and_takes_a_request_on_the_next_firing() -> None:
    """The traffic monitor's run (its script's ``main``; the notebook drives the same net):
    ``AutoSample``, drawn with its timing's row, is due every five minutes on a simulated
    clock that stands still; a run until 09:15 moves the clock to each due instant and
    samples there, each reading stamped with the instant its firing was due, and is
    classified; then the request the program put at the port through the inbox is taken
    first, at 09:15, and the run until 09:20 ends with the clock there."""
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    module = _load_notebook(EXAMPLES_DIR / "toy" / "interactive_traffic_monitor.py")
    sampler = module.build_interactive_monitor().transition_named("AutoSample")
    assert [row for row, _what in NodeLabel.transition_rows(sampler)] == ["AutoSample", "every 5min", "(auto_sample)"]
    net = asyncio.run(module.main())
    at = [module.START + datetime.timedelta(minutes=m) for m in (5, 10, 15, 15, 20)]
    assert [(entry.at, entry.source, entry.level, entry.verdict) for entry in net.place("Log").tokens] == [
        (at[0], "auto", 0.6, "ok"), (at[1], "auto", 0.673, "ok"), (at[2], "auto", 0.7, "ok"),
        (at[3], "user", 0.97, "ANOMALY"), (at[4], "auto", 0.673, "ok"),
    ]
    assert NetOperations.now(net) == at[4], "the run ends with the clock at until"
