import marimo

__generated_with = "0.23.9"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(
        r"""
        # Special case — returning an empty list

        Illustrates the case of sending an empty list to a `Place` destination. What a list
        becomes depends on the type of the place it goes to:

        - `Integer Lists` holds `list[int]`, so a list is one token there. The input `0`
          makes `Generate List of Integers` return `[]`, which lands in `Integer Lists` as a
          token like any other list.
        - `Final Output` holds `int`, so a list going there is a batch, one token per element.
          When `Pass Through List` takes that `[]` and returns it, no token is added to
          `Final Output`. Its arc says so: `at_least=0, at_most="any"`, drawn `0..any`,
          where an arc that declares nothing carries exactly one token.

        The net is fired **live**, one transition at a time:

        - **Step** — fire the next enabled transition and redraw the real (mutated) net.
        - **Repeat Step** — keep firing until no transition can be fired successfully.
        - **◀ Back / Forward ▶** — move through the states you have already visited.
        - **↺ Reset** — rebuild a fresh net.
        """
    )
    return


@app.cell
def _():
    import io
    import time

    from rustworkx.visualization import graphviz_draw

    from petritype.core.net_components import (
        Arcs,
        NetOperations,
        Transition,
        Place,
    )
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    return (
        Arcs,
        NetOperations,
        Transition,
        Place,
        RustworkxGraph,
        RustworkxToGraphviz,
        SimpleGraphvizVisualization,
        graphviz_draw,
        io,
        time,
    )


@app.cell
def _(io, mo):
    def to_frame(caption, pil_image):
        """Snapshot a PIL diagram as (caption, png_bytes, display_width_px)."""
        buffer = io.BytesIO()
        pil_image.save(buffer, format="PNG")
        return (caption, buffer.getvalue(), pil_image.width * 3 // 4)

    def render(session):
        """Render the state at the session's current history cursor."""
        caption, png, width = session["history"][session["cursor"]]
        total = len(session["history"]) - 1
        return mo.vstack(
            [
                mo.md(f"**{caption}**  ·  state {session['cursor']} / {total}"),
                mo.image(src=png, width=width),
            ]
        )

    return render, to_frame


@app.cell
def _():
    def generate_list_of_integers(n: int) -> list[int]:
        return [100 + x for x in range(n)]

    # A named (rather than lambda) transition function so it shows a clean name in the
    # rendered net instead of `build_net.<locals>.<lambda>`.
    def pass_through_list(lst):
        return lst

    return generate_list_of_integers, pass_through_list


@app.cell
def _(
    Arcs,
    NetOperations,
    Transition,
    Place,
    RustworkxGraph,
    generate_list_of_integers,
    pass_through_list,
):
    def build_net():
        """Construct a fresh net and its rustworkx view."""
        nodes_and_arcs = [
            Place(name="Input Number", type=int, tokens=[1, 2, 0, 3]),
            Transition(
                name="Generate List of Integers",
                function=generate_list_of_integers,
                inputs=[Arcs.take("n", "Input Number")],
                outputs=[Arcs.output("integer_lists", "Integer Lists")],
            ),
            Place(name="Integer Lists", type=list[int]),
            Transition(
                name="Pass Through List", function=pass_through_list,
                inputs=[Arcs.take("lst", "Integer Lists")],
                outputs=[Arcs.output("final_output", "Final Output", at_least=0, at_most="any")],
            ),
            Place(name="Final Output", type=int),
        ]
        net = NetOperations.build(nodes_and_arcs)
        pydigraph = RustworkxGraph.from_net(net)
        return net, pydigraph

    return (build_net,)


@app.cell
def _(NetOperations, RustworkxToGraphviz, graphviz_draw, to_frame):
    async def fire_one(session):
        """Fire one transition on the live net.

        Records a snapshot only if a transition actually fired. Returns the number of
        transitions fired — 0 means nothing was enabled, which is the signal to stop
        auto-stepping.
        """
        net = session["net"]
        pydigraph = session["pydigraph"]
        firing = await NetOperations.fire(net, wait=True)
        if firing is None:
            return 0
        index = len(session["history"])
        node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        image = graphviz_draw(
            pydigraph, node_attr_fn=node_attr_fn, edge_attr_fn=edge_attr_fn, method="dot"
        )
        session["history"].append(to_frame(f"Transition {index} — fired 1", image))
        return 1

    return (fire_one,)


@app.cell
def _(mo):
    step_button = mo.ui.run_button(label="Step", kind="neutral")
    repeat_button = mo.ui.run_button(label="Repeat Step", kind="success")
    back_button = mo.ui.run_button(label="◀ Back")
    forward_button = mo.ui.run_button(label="Forward ▶")
    reset_button = mo.ui.run_button(label="↺ Reset", kind="warn")
    return back_button, forward_button, repeat_button, reset_button, step_button


@app.cell
def _(SimpleGraphvizVisualization, build_net, reset_button, to_frame):
    _ = reset_button  # rebuild a fresh net whenever Reset is clicked
    _net, _pydigraph = build_net()
    session = {
        "net": _net,
        "pydigraph": _pydigraph,
        "history": [
            to_frame("Initial state — nothing fired yet", SimpleGraphvizVisualization.graph(_pydigraph))
        ],
        "cursor": 0,
    }
    return (session,)


@app.cell
async def _(
    back_button,
    fire_one,
    forward_button,
    mo,
    render,
    repeat_button,
    reset_button,
    session,
    step_button,
    time,
):
    _controls = mo.hstack(
        [step_button, repeat_button, back_button, forward_button, reset_button],
        justify="start",
    )

    if step_button.value:
        await fire_one(session)
        session["cursor"] = len(session["history"]) - 1
    elif repeat_button.value:
        for _ in range(1000):
            if not await fire_one(session):
                break
            session["cursor"] = len(session["history"]) - 1
            mo.output.replace(mo.vstack([_controls, render(session)]))
            time.sleep(0.8)
        session["cursor"] = len(session["history"]) - 1
    elif back_button.value:
        session["cursor"] = max(0, session["cursor"] - 1)
    elif forward_button.value:
        session["cursor"] = min(len(session["history"]) - 1, session["cursor"] + 1)

    mo.vstack([_controls, render(session)])
    return


if __name__ == "__main__":
    app.run()
