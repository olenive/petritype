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
        # Match up tokens — match lengths

        ### Motivations
        Sometimes we may want to operate on all the tokens in a given place or places.
        Here we have a simple example of using a transition function to pair up tokens from
        two different places.

        ### This example
        String tokens are matched against integers corresponding to the number of characters
        in the string. There may not be a unique set of matches, and not every token may
        match up.

        ### Petri net mechanics
        Each input arc is declared with `list_of="all"` and `at_least=1`, so rather than a
        single token from its place the transition function is handed *all* of them, as a
        list, once there is at least one; its `list[...]` annotations agree with it. The
        `placement_function` says where the returned tokens go, as an ordered list of output
        arc names and tokens (`Placement`) — here unmatched tokens are passed on (`PassOn`)
        back to their places, keeping their ids, along arcs that declare it:
        `passes_on="strings"` with `at_least=0`, since anything from none to all the arc
        took may go back.

        To avoid a futile cycle (endlessly extracting and re-depositing the same tokens
        once no match remains), the transition carries a `guard` — a firing condition
        the engine checks alongside token availability: when no string/length match is
        possible the transition is no longer enabled, so the run ends gracefully with
        the unmatched tokens still visible in their places.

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
    from typing import Optional

    from rustworkx.visualization import graphviz_draw

    from petritype import Guards, PassOn, Placement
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
        Guards,
        NetOperations,
        PassOn,
        Transition,
        Place,
        Optional,
        Placement,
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
def _(Optional, PassOn, Placement):
    def match_one_string_to_one_length(
        strings: list[str], lengths: list[int]
    ) -> tuple[list[str], list[int], Optional[tuple[str, int]]]:
        """An impure function that pulls a matching pair out of the input lists; the guard
        has made sure there is one."""
        for s in strings:
            for length in lengths:
                if len(s) == length:
                    strings.remove(s)
                    lengths.remove(length)
                    return strings, lengths, (s, length)

    def a_match_is_possible(strings: list[str], lengths: list[int]) -> bool:
        """Guard for Match Lengths, handed every string and every length its arcs would take:
        True while some string/length pair can still match."""
        return any(len(s) == length for s in strings for length in lengths)

    def place_result_tokens(
        result: tuple[list[str], list[int], Optional[tuple[str, int]]],
    ) -> Placement:
        """The unmatched strings and lengths passed on back to their places, and the pair,
        each along its output arc."""
        strings, lengths, matched_pair = result
        print("Placing result tokens:")
        print(f"  Some Strings: {strings}")
        print(f"  Some Lengths: {lengths}")
        print(f"  Matched Pair: {matched_pair}")
        return Placement(
            [("some_strings", PassOn(string)) for string in strings]
            + [("some_lengths", PassOn(length)) for length in lengths]
            + [("matched_pair", matched_pair)]
        )

    return a_match_is_possible, match_one_string_to_one_length, place_result_tokens


@app.cell
def _(
    Arcs,
    Guards,
    NetOperations,
    Transition,
    Place,
    Optional,
    RustworkxGraph,
    a_match_is_possible,
    match_one_string_to_one_length,
    place_result_tokens,
):
    def build_net():
        """Construct a fresh net and its rustworkx view."""
        nodes_and_arcs = [
            Place("Some Strings", str, ["a", "ab", "abc", "abcd"]),
            Place("Some Lengths", int, [2, 3, 4, 5, 99]),
            Transition(
                "Match Lengths",
                match_one_string_to_one_length,
                placement_function=place_result_tokens,
                guard=Guards.function(a_match_is_possible),
                inputs=[
                    Arcs.take("strings", "Some Strings", list_of="all", at_least=1),
                    Arcs.take("lengths", "Some Lengths", list_of="all", at_least=1),
                ],
                outputs=[
                    Arcs.output("some_strings", "Some Strings", passes_on="strings", at_least=0),
                    Arcs.output("some_lengths", "Some Lengths", passes_on="lengths", at_least=0),
                    Arcs.output("matched_pair", "Matched Pair"),
                ],
            ),
            Place("Matched Pair", Optional[tuple[str, int]], []),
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
