import marimo

__generated_with = "0.23.9"
app = marimo.App(width="full")


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(
        r"""
        # Traffic light — every car waiting goes when the light turns green

        A light cycles red, green, amber and red again, and cars wait at it
        (`examples/arcs_on_empty_places/traffic_light.py`, the conformance net
        `traffic-light`). The light is one place, `Light`, and its one token is its colour:
        `red`, `green` or `amber`, and the picture fills the place in that colour. Cars wait in
        `Waiting`, oldest first, and go to `Passed`. Three transitions, one that changes the
        light, one that moves the cars and one that holds the light:

        - `Change` takes the light and puts the next colour back: red to green, green to amber,
          amber to red. It is unguarded, so the light cycles by itself.
        - `Go` **takes every car** in `Waiting` (a reset arc, `Arcs.take(..., list_of="all")`:
          every car waiting, oldest first) and **reads** `Light` (a read arc, `Arcs.read`: the
          colour is looked at, not taken, so the light stays green), and is guarded on the
          light being green and someone waiting. Everyone who waited at red goes at once when
          the light is green; a car arriving while it is green goes straight through; a car
          arriving at amber or red waits.
        - `Hold` **waits for its launch**: an officer holding the light at its colour. Fired,
          it is *reserved*, not launched: it reads the light and holds it, so `Change`, which
          takes the light, waits and the light stays as it is, while its function does not
          run. A `launch` lets it go with a reason, which its function reads as its firing's
          `launch_value` and notes in `Holds`: `held at red for the parade`, its landing
          carrying the firing's note, `held for the parade`. While reserved, it is drawn
          light goldenrod.

        Why the guard needs someone waiting: a reset arc with no least accepts an empty place,
        so without it `Go` could fire at every green taking nothing, and, declared first, it
        would win every step and the light would stick on green. With it, the step goes to
        `Change` whenever nobody is waiting.

        **Nothing drives this net but its own rules**, and cars arriving from outside. The light
        never stops, so the example follows a schedule of arrivals: the light goes green with
        nobody waiting, then amber; Car 1 and Car 2 arrive at amber and wait through red; the
        light goes green and `Go` takes both at once; Car 3 arrives while the light is green
        and goes straight through. After six firings every car has passed, and the light would
        go on cycling.

        - **Step** — one firing, the cars the schedule has due arriving first. Once the
          schedule is over it keeps the light going round.
        - **Repeat Step** — play the schedule to its end, one firing at a time.
        - **◀ Back / Forward ▶** — move through the states already visited.
        - **＋ Car** — a car arrives now: at green `Go` can take it straight through, at amber or
          red it waits for green.
        - **✋ Hold** — an officer holds the light: `Hold` is reserved, and the light cannot
          change until it is released.
        - **Release** — the officer lets the light go for the reason chosen beside it: `Hold`'s
          reservation is launched with it, the launch control a viewer shows lit while the
          light is held.
        - **↺ Reset** — the light back to red, nobody waiting.

        **Reading the picture.** The last firing is outlined in magenta. A solid line takes
        tokens; a dotted, fainter line with an arrowhead reads a token and leaves it in place. A
        hollow square at the place marks an arc that takes every token, zero or more: the reset
        arc is solid with a hollow square.
        """
    )
    return


@app.cell
def _():
    import asyncio
    import io

    from rustworkx.visualization import graphviz_draw

    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype import NotEnabledError, NotReservedError
    from traffic_light import REASONS, build_traffic_light, cars, colour, enabled, fire, hold_light, put, release

    return (
        NotEnabledError,
        NotReservedError,
        REASONS,
        RustworkxGraph,
        RustworkxToGraphviz,
        asyncio,
        build_traffic_light,
        cars,
        colour,
        enabled,
        fire,
        graphviz_draw,
        hold_light,
        io,
        put,
        release,
    )


@app.cell
def _(RustworkxToGraphviz, enabled, graphviz_draw, io):
    # The light's place is filled with the colour its token names.
    LAMPS = {"red": "tomato", "green": "limegreen", "amber": "orange"}

    def picture(session):
        """The junction as it stands, as ``(png_bytes, width)``."""
        net = session["net"]
        node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)

        def lit(node):
            attrs = node_attr_fn(node)
            if node.name == "Light" and hasattr(node, "tokens"):
                attrs["fillcolor"] = LAMPS.get(node.tokens[0], "gray80") if node.tokens else "gray80"
            return attrs

        # Left to right, like the road: the cars flow from Waiting to Passed through Go, and
        # the light sits beside them with its own loop through Change.
        image = graphviz_draw(
            session["pydigraph"], node_attr_fn=lit, edge_attr_fn=edge_attr_fn, method="dot",
            graph_attr={"rankdir": "LR"},
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue(), min(image.width, 900)

    def snapshot(session, caption):
        """Record the junction as it stands, ``(caption, png_bytes, width)``: the frames the
        notebook tests and the gallery replay. What is enabled is kept beside each."""
        png, width = picture(session)
        session["history"].append((caption, png, width))
        session["enabled"].append(enabled(session["net"]))

    return picture, snapshot


@app.cell
def _(NotEnabledError, NotReservedError, cars, colour, fire, hold_light, put, release, snapshot):
    # The example's schedule: how many cars arrive before each firing, by firing number, as
    # in the transcript's script. Car 1 and Car 2 arrive at amber, before the third firing,
    # and wait through red; Car 3 arrives while the light is green, before the sixth.
    ARRIVALS = {3: 2, 6: 1}

    def arrive(session, count):
        """``count`` cars arrive, named in the order cars come in, as an ``inject`` puts them
        in. Returns their names and the light's colour when they came."""
        names = [f"Car {session['cars'] + n}" for n in range(1, count + 1)]
        session["cars"] += count
        light = colour(session["net"])
        put(session["net"], {"Waiting": names})
        return names, light

    def by_hand(session):
        """A car arrives now, outside the schedule; recorded as a state of its own."""
        (name,), light = arrive(session, 1)
        then = "Go can take it straight through" if light == "green" else "it waits for green"
        snapshot(session, f"{name} arrives at {light}: {then}")

    def over(session):
        """Whether the example is over: every car on the schedule has arrived, and nobody is
        waiting (a car put in by hand included)."""
        return session["firings"] >= max(ARRIVALS) and not session["net"].place("Waiting").tokens

    async def fire_one(session, show=None, keep_going=False):
        """One firing of the example, the engine's own choice: the cars the schedule has due
        arrive first, and ``show`` (the notebook's animation; the tests pass none) is awaited
        with them. Returns 1, or 0 once every car has passed (the light never stops, so the
        cars say when the example is over) unless ``keep_going`` asks to watch the light go
        round."""
        if over(session) and not keep_going:
            return 0
        came = ""
        due = ARRIVALS.get(session["firings"] + 1, 0)
        if due:
            names, light = arrive(session, due)
            if show is not None:
                await show(f"{cars(names)} {'arrives' if due == 1 else 'arrive'} at {light}")
            came = f"{cars(names)} arrived at {light}. "
        what = await fire(session["net"])
        if what is None:
            return 0
        session["firings"] += 1
        snapshot(session, f"Firing {session['firings']} — {came}{what}")
        return 1

    async def hold_one(session):
        """An officer holds the light: ``Hold`` reserved, recorded as a state of its own.
        Returns a note when it is refused: one officer, one hold (its auto-concurrency)."""
        try:
            what = await hold_light(session["net"])
        except NotEnabledError:
            return "The light is held already: release it first."
        snapshot(session, what)
        return None

    async def release_one(session, reason):
        """The officer lets the light go for ``reason``: ``Hold`` launched, recorded as a state
        of its own. Returns a note when nothing is held."""
        try:
            what = await release(session["net"], reason)
        except NotReservedError:
            return "Nothing is held: Hold first."
        snapshot(session, what)
        return None

    return by_hand, fire_one, hold_one, over, release_one


@app.cell
def _(REASONS, mo):
    step_button = mo.ui.run_button(label="Step", kind="neutral")
    repeat_button = mo.ui.run_button(label="Repeat Step", kind="success")
    back_button = mo.ui.run_button(label="◀ Back")
    forward_button = mo.ui.run_button(label="Forward ▶")
    car_button = mo.ui.run_button(label="＋ Car")
    hold_button = mo.ui.run_button(label="✋ Hold")
    reason = mo.ui.dropdown(options=list(REASONS), value="parade", label="for the")
    release_button = mo.ui.run_button(label="Release")
    reset_button = mo.ui.run_button(label="↺ Reset", kind="warn")
    return (
        back_button,
        car_button,
        forward_button,
        hold_button,
        reason,
        release_button,
        repeat_button,
        reset_button,
        step_button,
    )


@app.cell
def _(RustworkxGraph, build_traffic_light, reset_button, snapshot):
    _ = reset_button  # the light back to red, nobody waiting, whenever Reset is clicked
    _net = build_traffic_light(record_events=False)
    session = {
        "net": _net,
        "pydigraph": RustworkxGraph.from_net(_net),
        "history": [],
        "enabled": [],
        "cursor": 0,
        "firings": 0,
        "cars": 0,
    }
    snapshot(session, "The light is red and nobody is waiting")
    return (session,)


@app.cell
async def _(
    asyncio,
    back_button,
    by_hand,
    car_button,
    enabled,
    fire_one,
    forward_button,
    hold_button,
    hold_one,
    mo,
    over,
    picture,
    reason,
    release_button,
    release_one,
    repeat_button,
    reset_button,
    session,
    step_button,
):
    def _view(live=None, note=None):
        """The state at the cursor; or, while a firing plays, the junction as it stands, with
        ``live`` for its caption."""
        if live is None:
            _caption, _png, _width = session["history"][session["cursor"]]
            _now = session["enabled"][session["cursor"]]
            _where = f"state {session['cursor']} / {len(session['history']) - 1}"
        else:
            (_png, _width), _caption = picture(session), live
            _now, _where = enabled(session["net"]), "arriving"
        _so_far = "\n".join(f"- {caption}" for caption, _p, _w in session["history"][1 : session["cursor"] + 1])
        return mo.vstack([
            mo.hstack(
                [step_button, repeat_button, back_button, forward_button, car_button, hold_button, reason,
                 release_button, reset_button],
                justify="start",
            ),
            mo.md(
                f"**{_caption}**\n\n"
                f"Enabled now: **{', '.join(_now) or 'nothing'}**  ·  {_where}"
                + (f"\n\n_{note}_" if note else "")
            ),
            mo.hstack(
                [
                    mo.image(src=_png, width=_width),
                    mo.vstack([mo.md("**What has happened**"), mo.md(_so_far or "_nothing yet_")]),
                ],
                justify="start",
                align="start",
                gap=2,
            ),
        ])

    async def _show(caption):
        mo.output.replace(_view(live=caption))
        await asyncio.sleep(1.0)  # slow the animation for watchability (not the firing)

    def _latest():
        session["cursor"] = len(session["history"]) - 1

    _note = None
    if step_button.value:
        await fire_one(session, show=_show, keep_going=True)
        _latest()
    elif repeat_button.value:
        _latest()
        if over(session):
            _note = (
                "The example is over: every car has passed. Step keeps the light going round, "
                "＋ Car sends another car, ↺ Reset plays it again."
            )
        while await fire_one(session, show=_show):
            _latest()
            mo.output.replace(_view())
            await asyncio.sleep(1.0)  # slow the animation for watchability (not the firing)
    elif back_button.value:
        session["cursor"] = max(0, session["cursor"] - 1)
    elif forward_button.value:
        session["cursor"] = min(len(session["history"]) - 1, session["cursor"] + 1)
    elif car_button.value:
        by_hand(session)
        _latest()
    elif hold_button.value:
        _note = await hold_one(session)
        _latest()
    elif release_button.value:
        _note = await release_one(session, reason.value)
        _latest()

    _view(note=_note)
    return


if __name__ == "__main__":
    app.run()
