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
        # State machines — moving between rooms

        A Petri net equivalent to a state machine: a game character moves between rooms. The
        **places are rooms**, the **token is the character**, and each room has **one
        transition, its way out**. Where the character goes is not fixed by the net's shape:
        `Leave Hallway` has an output arc to each neighbouring room, and its **distribution
        function** decides, firing by firing, which one the character takes.

        - The body, `move_from_room_to_room(character, destination)`, hands back the character
          and the room the player chose. The choice arrives as the net parameter
          `destination`, which a **Go to** button sets (a `SetParam` command) just before
          it steps the net.
        - The distribution function, `direct_to_chosen_room`, turns that pair into
          `Results(**{destination: character})`: each output arc is named after its room, so the
          room named gets the token, and the transition's other output arcs get nothing: each
          of `Leave Hallway`'s two arcs declares `at_least=0, at_most=1`, drawn `0..1`.
        - Each move's **guard** is its room's doors: the transition is enabled only when the
          destination is one of that room's exits. Ask for a room with no door from where the
          character stands and no move is enabled, so nothing fires.

        After each move the transition that fired is outlined in magenta, with the one output
        arc its distribution function used. **↺ Reset** puts the character back in the
        Entrance Chamber.

        > This may not be a sensible modelling choice if movement mechanics are identical for
        > every location, but it illustrates the state-machine correspondence.
        """
    )
    return


@app.cell
def _():
    import asyncio
    import io

    from pydantic import BaseModel
    from rustworkx.visualization import graphviz_draw

    from petritype import Guards, Results
    from petritype.core.net_components import (
        Arcs,
        NetOperations,
        Transition,
        Place,
    )
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.runtime import RunContext, Runner, SetParam

    return (
        Arcs,
        BaseModel,
        Guards,
        NetOperations,
        Transition,
        Place,
        Results,
        RunContext,
        Runner,
        RustworkxGraph,
        RustworkxToGraphviz,
        SetParam,
        asyncio,
        graphviz_draw,
        io,
    )


@app.cell
def _(BaseModel):
    class Physical(BaseModel):
        name: str

    return (Physical,)


@app.cell
def _(
    Arcs,
    Guards,
    NetOperations,
    Transition,
    Place,
    Physical,
    Results,
):
    # Where the doors lead from each room.
    EXITS = {
        "Entrance Chamber": ["Hallway"],
        "Hallway": ["Entrance Chamber", "Treasure Room"],
        "Treasure Room": ["Hallway"],
    }

    def move_from_room_to_room(character: Physical, destination: str) -> tuple[Physical, str]:
        """The character and the room the player chose (the net parameter ``destination``)."""
        return character, destination

    def direct_to_chosen_room(movement_info: tuple[Physical, str]) -> Results:
        """Distribution function that routes the character to the chosen destination, along
        the output arc named after it. A room's name is not a Python identifier, so it is
        given through ``**``."""
        character, destination = movement_info
        return Results(**{destination: character})

    def doors_of(room: str):
        """A move's guard, asking the parameter ``destination``: enabled only when it is one
        of ``room``'s exits. Each room's is a function of its own, so each has a name of its
        own."""
        return Guards.function(
            lambda destination: destination in EXITS[room],
            name="a_door_of_" + room.lower().replace(" ", "_"),
        )

    def build_rooms():
        """The map, with the character in the Entrance Chamber and no destination chosen."""
        nodes_and_arcs = [
            Place(name="Entrance Chamber", type=Physical, tokens=[Physical(name="character")]),
            Transition(
                name="Leave Entrance",
                function=move_from_room_to_room,
                output_distribution_function=direct_to_chosen_room,
                guard=doors_of("Entrance Chamber"),
                inputs=[Arcs.take("character", "Entrance Chamber")],
                outputs=[Arcs.output("Hallway", "Hallway")],
            ),
            # The hub: one move, two doors, and the distribution function picks the door.
            Place(name="Hallway", type=Physical),
            Transition(
                name="Leave Hallway",
                function=move_from_room_to_room,
                output_distribution_function=direct_to_chosen_room,
                guard=doors_of("Hallway"),
                inputs=[Arcs.take("character", "Hallway")],
                outputs=[
                    Arcs.output("Entrance Chamber", "Entrance Chamber", at_least=0, at_most=1),
                    Arcs.output("Treasure Room", "Treasure Room", at_least=0, at_most=1),
                ],
            ),
            Place(name="Treasure Room", type=Physical),
            Transition(
                name="Leave Treasure Room",
                function=move_from_room_to_room,
                output_distribution_function=direct_to_chosen_room,
                guard=doors_of("Treasure Room"),
                inputs=[Arcs.take("character", "Treasure Room")],
                outputs=[Arcs.output("Hallway", "Hallway")],
            ),
        ]
        return NetOperations.build(nodes_and_arcs, params={"destination": None})

    return EXITS, build_rooms


@app.cell
def _(RustworkxToGraphviz, graphviz_draw, io, mo):
    def draw(session):
        """The map as it stands, the last move and the door it used in magenta."""
        node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(
            session["net"], lambda token: token.name
        )
        image = graphviz_draw(session["pydigraph"], node_attr_fn=node_attr_fn, edge_attr_fn=edge_attr_fn, method="dot")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return mo.image(src=buffer.getvalue(), width=image.width * 3 // 4)

    return (draw,)


@app.cell
def _(EXITS, mo):
    go_buttons = mo.ui.dictionary({room: mo.ui.run_button(label=f"🚶 Go to {room}") for room in EXITS})
    reset_button = mo.ui.run_button(label="↺ Reset", kind="warn")
    return go_buttons, reset_button


@app.cell
def _(RunContext, RustworkxGraph, asyncio, build_rooms, reset_button):
    _ = reset_button  # back to the start whenever Reset is clicked
    _net = build_rooms()
    session = {
        "net": _net,
        "ctx": RunContext(net=_net, inbox=asyncio.Queue()),
        "pydigraph": RustworkxGraph.from_net(_net),
        "moves": [],
        "said": "The character is in the Entrance Chamber. Choose where to go.",
    }
    return (session,)


@app.cell
async def _(EXITS, NetOperations, Runner, SetParam, draw, go_buttons, mo, reset_button, session):
    def _room():
        return next(place.name for place in session["net"].places if place.tokens)

    _chosen = next((room for room, clicked in go_buttons.value.items() if clicked), None)
    if _chosen is not None:
        _from = _room()
        # The button only produces a command; it is applied, then the net fires one move.
        session["ctx"].inbox.put_nowait(SetParam("destination", _chosen))
        Runner.drain_inbox(session["ctx"])
        if await NetOperations.fire(session["net"], wait=True):
            _fired = session["net"].last_landed
            session["moves"].append(f"{_fired}: {_from} → {_room()}")
            session["said"] = (
                f"**{_fired}** fired, and its distribution function sent the character to the "
                f"**{_room()}**."
            )
        elif _chosen == _from:
            session["said"] = (
                f"The character is already in the {_from}, and no door leads from a room to itself: "
                "no move is enabled, so nothing fired."
            )
        else:
            session["said"] = (
                f"There is no door from the {_from} to the {_chosen}: no move's guard allows it, "
                "so nothing fired."
            )

    _doors = ", ".join(EXITS[_room()])
    _moves = "\n".join(f"{n}. {move}" for n, move in enumerate(session["moves"], 1))
    mo.vstack([
        mo.hstack([*(go_buttons[room] for room in EXITS), reset_button], justify="start"),
        mo.md(f"{session['said']}\n\nThe character is in the **{_room()}**. Doors from here: {_doors}."),
        draw(session),
        mo.md(f"**Moves so far**\n\n{_moves or '_none yet_'}"),
    ])
    return


if __name__ == "__main__":
    app.run()
