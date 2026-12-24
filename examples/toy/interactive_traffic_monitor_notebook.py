"""Live UI for the interactive traffic monitor (companion to
interactive_traffic_monitor.py).

A marimo notebook that runs the monitor on its simulated clock, five minutes at a
time, and lets you inject your own traffic level live. Demonstrates a timed
transition, due every five minutes, and next-fire responsiveness: an injected
reading is handled before any sample due at the same instant.

marimo comes with the `examples` extra; from the repo root:

    uv run --extra examples marimo edit examples/toy/interactive_traffic_monitor_notebook.py
"""

import marimo

__generated_with = "0.23.9"
app = marimo.App(width="medium")


@app.cell
def _():
    import asyncio
    import io

    import marimo as mo
    from interactive_traffic_monitor import (
        ANOMALY_THRESHOLD,
        SAMPLE_EVERY,
        START,
        UserRequest,
        build_interactive_monitor,
    )

    from petritype import Extend, NetOperations, RunContext, Runner, TransitionStatuses
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    return (
        ANOMALY_THRESHOLD,
        Extend,
        NetOperations,
        RunContext,
        Runner,
        RustworkxGraph,
        SAMPLE_EVERY,
        START,
        SimpleGraphvizVisualization,
        TransitionStatuses,
        UserRequest,
        asyncio,
        build_interactive_monitor,
        io,
        mo,
    )


@app.cell
def _(mo):
    mo.md("""
    # Interactive traffic monitor

    The net **samples** a traffic level and **classifies** it. `AutoSample` is a
    **timed transition**, `timing=Timings.every(timedelta(minutes=5))`, drawn as its
    row **every 5min**: it is due at each five minutes on the net's clock.

    The net goes by a **simulated clock** from 09:00 that stands still. Each
    **Run 5 min** is `Runner.run(ctx, until=now + 5 min)`: the run moves the clock to
    each instant something is due, fires what is due there, and ends with the clock
    at `until`. Each reading is stamped with the instant its firing was due
    (`FiringInfo.due_at`). The watch ends at 09:30; **Reset** starts it again.

    - **Run 5 min**, or **Auto-run** at each tick.
    - **slider + Inject**: override with your level. Inject puts
      `Extend("Requests", [UserRequest(level=...)])` on the inbox, and the `Runner`
      applies it at the net's port, `Requests`. It is handled on the next firing,
      ahead of a sample due at the same instant (priorities, no preemption).
    """)
    return


@app.cell
def _(START):
    # The watch is half an hour of the net's clock.
    WATCH_ENDS = START.replace(minute=30)
    return (WATCH_ENDS,)


@app.cell
def _(RustworkxGraph, SimpleGraphvizVisualization, io):
    def snapshot(session, caption):
        """The net as it stands, its places with their tokens and each transition's
        rows, appended to the session's frames as ``(caption, png_bytes, width)``."""
        picture = SimpleGraphvizVisualization.graph(RustworkxGraph.from_net(session["ctx"].net))
        buffer = io.BytesIO()
        picture.save(buffer, format="PNG")
        session["history"].append((caption, buffer.getvalue(), min(picture.width, 720)))

    return (snapshot,)


@app.cell
def _(NetOperations, Runner, SAMPLE_EVERY, WATCH_ENDS, snapshot):
    async def fire_one(session):
        """Five minutes on the net's clock: a run until then. Returns 1, or 0 once
        the watch is over."""
        ctx = session["ctx"]
        now = NetOperations.now(ctx.net)
        if now >= WATCH_ENDS:
            return 0
        before = len(ctx.net.place("Log").tokens)
        await Runner.run(ctx, until=now + SAMPLE_EVERY)
        new = ctx.net.place("Log").tokens[before:]
        said = "; ".join(f"{c.source} at {c.at:%H:%M}, {c.level:.3f} {c.verdict}" for c in new)
        snapshot(session, f"{NetOperations.now(ctx.net):%H:%M}: {said or 'nothing due'}")
        return 1

    return (fire_one,)


@app.cell
def _(mo):
    # A counter that the action cells bump to force the display to re-render
    # (marimo reacts to value changes, not in-place changes to the net).
    get_tick, set_tick = mo.state(0)
    return get_tick, set_tick


@app.cell
def _(mo):
    level = mo.ui.slider(
        0.0, 1.0, value=0.95, step=0.01, label="User traffic level", show_value=True
    )
    inject = mo.ui.run_button(label="Inject reading")
    run = mo.ui.run_button(label="Run 5 min")
    reset = mo.ui.run_button(label="↺ Reset", kind="warn")
    playing = mo.ui.switch(label="Auto-run")
    refresher = mo.ui.refresh(default_interval="1s", label="tick")
    return inject, level, playing, refresher, reset, run


@app.cell
def _(inject, level, mo, playing, refresher, reset, run):
    mo.hstack(
        [
            mo.vstack([playing, refresher]),
            run,
            mo.vstack([level, inject]),
            reset,
        ],
        justify="start",
        gap=2,
    )
    return


@app.cell
def _(RunContext, asyncio, build_interactive_monitor, reset, snapshot):
    _ = reset  # a fresh watch whenever Reset is clicked
    # The Runner changes the net in place.
    session = {"ctx": RunContext(net=build_interactive_monitor(), inbox=asyncio.Queue()), "history": []}
    snapshot(session, "09:00: the clock stands still; AutoSample is due at 09:05")
    return (session,)


@app.cell
async def _(fire_one, playing, refresher, run, session, set_tick):
    refresher.value  # depend on the tick so this re-runs each interval
    if run.value or playing.value:
        await fire_one(session)
        set_tick(lambda v: v + 1)
    return


@app.cell
def _(Extend, NetOperations, Runner, UserRequest, inject, level, session, set_tick, snapshot):
    if inject.value:
        session["ctx"].inbox.put_nowait(Extend("Requests", [UserRequest(level=level.value)]))
        Runner.drain_inbox(session["ctx"])  # applied now, so Pending shows it before the next run
        _now = NetOperations.now(session["ctx"].net)
        snapshot(session, f"{_now:%H:%M}: a request for {level.value:.2f} waits at Requests")
        set_tick(lambda v: v + 1)
    return


@app.cell
def _(ANOMALY_THRESHOLD, NetOperations, TransitionStatuses, get_tick, mo, session):
    get_tick()  # re-render whenever an action bumps the tick
    net = session["ctx"].net
    _caption, _png, _width = session["history"][-1]

    requests = net.place("Requests").tokens
    readings = net.place("Readings").tokens
    log = net.place("Log").tokens
    due = TransitionStatuses.of(net, "AutoSample").due

    def _row(c):
        flag = "🚨" if c.verdict == "ANOMALY" else ""
        who = "👤 user" if c.source == "user" else "auto"
        return f"| {c.at:%H:%M} | {flag} | {who} | {c.level:.3f} | {c.verdict} |"

    recent = log[-15:][::-1]
    table = "\n".join(
        ["| at | | source | level | verdict |", "|--|--|--|--|--|"] + [_row(c) for c in recent]
    )

    mo.vstack([
        mo.md(f"**{_caption}**"),
        mo.image(_png, alt="Petri net state", width=_width),
        mo.md(
            f"""
            **Clock** {NetOperations.now(net):%H:%M} · AutoSample due at
            {"-" if due is None else f"{due:%H:%M}"} · **Pending** requests: `{len(requests)}` ·
            readings: `{len(readings)}` · anomaly threshold: `{ANOMALY_THRESHOLD}`

            **Log (newest first)**

            {table if recent else "_(nothing yet: press **Run 5 min** or turn on **Auto-run**)_"}
            """
        ),
    ])
    return


if __name__ == "__main__":
    app.run()
