import marimo

__generated_with = "0.23.9"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Parcel sorter: a net that runs while you poke it

    A tiny net, `Inbox → Sort → Sorted`, runs on marimo's `mo.ui.refresh` timer: each tick
    applies any queued input (`Runner.drain_inbox`) and fires one transition, the net's
    choice, if one is enabled (`NetOperations.fire`).

    The controls are a control-map `{name: ControlSpec}`, kept off the net and rendered by
    `petritype.marimo_controls`. A control only puts a command on the `RunContext`'s inbox,
    and the `Runner` applies it as soon as it is pressed; nothing else changes the net.

    - **📦 New parcel** → `Extend("Inbox", [Parcel(...)])`.
    - **Sorter on** → `SwitchOn("Sort")` or `SwitchOff("Sort")`. Switch it off and parcels
      wait in `Inbox`; switch it on and they are sorted, one a tick.
    - **▶ Sort one** → `Fire("Sort")`: one firing launched now, if `Sort` can launch;
      otherwise it is refused, the reason logged. Set the timer to *off* to sort by hand.
    - **🗑 Clear sorted** → `SetTokens("Sorted", [])`.
    - **↺ Reset** builds a new net.

    `Inbox` and `Sorted` are the net's ports, drawn with a dotted outline. The net is
    encapsulated, as every net not declared exposed is, so a write from the program lands
    at a port and nowhere else. The controls write only these two places.

    > In a notebook marimo owns the clock, so its timer drives `NetOperations.fire`. When the
    > program owns the loop, a server or a script, `Runner.run_indefinitely(ctx, pace=...)`
    > runs the net by rounds until `ctx.stop` is set, waking for input when it has nothing
    > to fire. Petritype fires as fast as it is asked; the pace here is the timer's.
    """)
    return


@app.cell
def _():
    import asyncio
    import io
    from itertools import count

    from pydantic import BaseModel
    from rustworkx.visualization import graphviz_draw

    from petritype import Arcs, ControlSpec, NetOperations, PassOn, Place, RunContext, Runner, SetTokens, Transition
    from petritype.marimo_controls import build_controls, controls_row, drain_controls
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    return (
        Arcs,
        BaseModel,
        ControlSpec,
        NetOperations,
        PassOn,
        Place,
        RunContext,
        Runner,
        RustworkxGraph,
        RustworkxToGraphviz,
        SetTokens,
        Transition,
        asyncio,
        build_controls,
        controls_row,
        count,
        drain_controls,
        graphviz_draw,
        io,
    )


@app.cell
def _(BaseModel):
    class Parcel(BaseModel):
        id: int

    return (Parcel,)


@app.cell
def _(Arcs, NetOperations, Parcel, PassOn, Place, RustworkxGraph, Transition):
    def sort_parcel(parcel: Parcel) -> PassOn[Parcel]:
        return PassOn(parcel)

    def build_net():
        net = NetOperations.build([
            Place(name="Inbox", type=Parcel, port=True),
            Transition(
                name="Sort", function=sort_parcel,
                inputs=[Arcs.take("parcel", "Inbox")],
                outputs=[Arcs.output("sorted", "Sorted", passes_on="parcel")],
            ),
            Place(name="Sorted", type=Parcel, port=True),
        ])
        return net, RustworkxGraph.from_net(net)

    return (build_net,)


@app.cell
def _(RustworkxToGraphviz, graphviz_draw, io, mo):
    def draw(session):
        """The live net at three quarters of its drawn width, its last firing outlined in magenta."""
        node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(session["ctx"].net)
        image = graphviz_draw(session["pydigraph"], node_attr_fn=node_attrs, edge_attr_fn=arc_attrs, method="dot")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return mo.image(src=buffer.getvalue(), width=image.width * 3 // 4)

    return (draw,)


@app.cell
def _(mo):
    # Shown by the cell that makes them, which a tick or a press does not run again.
    refresh = mo.ui.refresh(default_interval="0.25s", label="Timer")
    reset_button = mo.ui.run_button(label="↺ Reset", kind="warn")
    mo.hstack([refresh, reset_button], justify="start")
    return refresh, reset_button


@app.cell
def _(RunContext, asyncio, build_net, count, reset_button):
    _ = reset_button  # a new net and inbox whenever Reset is clicked
    _net, _pydigraph = build_net()
    session = {
        "ctx": RunContext(net=_net, inbox=asyncio.Queue()),
        "pydigraph": _pydigraph,
        "parcel_ids": count(1),
        "last_values": {},
    }
    return (session,)


@app.cell
def _(ControlSpec, Parcel, SetTokens, build_controls, controls_row, session):
    # The control-map: each control's value becomes a command on the inbox. Made again on Reset.
    def _new_parcel(_clicked):
        return Parcel(id=next(session["parcel_ids"]))

    control_map = {
        "add": ControlSpec.inject("Inbox", _new_parcel, "📦 New parcel"),
        "sorter": ControlSpec.switch("Sort", "Sorter on"),
        "sort": ControlSpec.fire("Sort", "▶ Sort one"),
        "clear": ControlSpec(
            "Sorted", "button", "🗑 Clear sorted", lambda _clicked: SetTokens("Sorted", []), {"kind": "warn"},
        ),
    }
    controls = build_controls(control_map)
    controls_row(controls, control_map)
    return control_map, controls


@app.cell
def _(Runner, control_map, controls, drain_controls, session):
    # Runs on each press: the pressed control's command goes on the inbox and is applied now.
    drain_controls(control_map, controls, session["ctx"], session["last_values"])
    applied = Runner.drain_inbox(session["ctx"])
    return (applied,)


@app.cell
async def _(NetOperations, Runner, refresh, session):
    _ = refresh.value  # the clock: this cell runs again at each tick
    Runner.drain_inbox(session["ctx"])
    fired = await NetOperations.fire(session["ctx"].net, wait=True) is not None
    return (fired,)


@app.cell
def _(applied, draw, fired, mo, session):
    _ = applied, fired  # drawn again after every press and every tick
    _ctx = session["ctx"]
    _sorter = "🟥 OFF" if "Sort" in _ctx.net.switched_off else "🟩 ON"
    _waiting = len(_ctx.net.place("Inbox").tokens)
    _sorted = [parcel.id for parcel in _ctx.net.place("Sorted").tokens]
    mo.vstack([
        mo.md(f"**Sorter:** {_sorter}  ·  **Inbox waiting:** {_waiting}  ·  **Sorted:** {_sorted}"),
        draw(session),
    ])
    return


if __name__ == "__main__":
    app.run()
