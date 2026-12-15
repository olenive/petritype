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
        # Wildlife — token keys, queries and a filtered view

        Habitats are places; every token is one species in one habitat and carries its own
        category as a **key** (`species`, `class`, `diet`;
        `examples/token_view_filtering/wildlife.py`). The tabs below are built from
        `Query.distinct`, one per value of `class`, plus **all**; pick one and the net is
        drawn through that filter: a place lists only the tokens it keeps, its header reads
        `matching / count`, and it says how many tokens the filter hides, so a hidden token is
        never mistaken for an absent one. The table under the picture is the same question
        asked of the net directly, `Query.matches(net, filter)`.

        - **Season: Autumn** (the default) lets the birds migrate: `Migrate Forest Wetland`
          and `Migrate Tundra Wetland` take, through a **keyed arc**, the oldest bird of
          their habitat wherever it stands and leave every other token where it is. Switch it
          off for summer and the migrations are no longer enabled.
        - **Step** fires one transition. From the seed, in autumn: the robin and the
          woodpecker leave the forest and the snowy owl the tundra, and `Settle` lands all
          three in the wetland; the savanna's egrets spread three times, half of them to the
          wetland each time (1500 → 750 → 375 → 187); the forest's deer thin five times
          (300 → 9, a floor of ten) and the tundra's lemmings crash five times (2000 → 62).
          Nineteen firings, then nothing is enabled.
        - **↺ Reset** rebuilds the net.

        **Reading the arcs.** An arrow moves tokens (consumed from a place, produced into
        one). `Spread Savanna Wetland` takes the savanna's oldest bird above the threshold (the
        egret, not the zebra in front of it), `Decline Forest` the forest's oldest herbivore
        above ten and `Decline Tundra` the lemmings above a hundred, each arc's filter saying
        which, and each puts a new token with the smaller population back into its habitat.
        `Migrate` and `Settle` move the token.
        """
    )
    return


@app.cell
def _():
    import asyncio
    import io

    from rustworkx.visualization import graphviz_draw

    from petritype.core.filters import Filters
    from petritype.core.keys import Query
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype import NetOperations
    from petritype.runtime import RunContext, Runner, SetParam
    from wildlife import build_wildlife

    return (
        Filters,
        NetOperations,
        Query,
        RunContext,
        Runner,
        RustworkxGraph,
        RustworkxToGraphviz,
        SetParam,
        asyncio,
        build_wildlife,
        graphviz_draw,
        io,
    )


@app.cell
def _(mo):
    step_button = mo.ui.run_button(label="▶ Step", kind="success")
    reset_button = mo.ui.run_button(label="↺ Reset", kind="warn")
    autumn = mo.ui.switch(label="Season: Autumn", value=True)
    return autumn, reset_button, step_button


@app.cell
def _(Query, RunContext, RustworkxGraph, asyncio, build_wildlife, reset_button):
    _ = reset_button  # rebuild whenever Reset is clicked
    _net = build_wildlife()
    session = {
        "net": _net,
        "pydigraph": RustworkxGraph.from_net(_net),
        "ctx": RunContext(net=_net, inbox=asyncio.Queue()),
        "last_autumn": None,
    }
    # One tab per class the net holds, in order of first appearance, plus "all".
    class_values = ["all", *Query.distinct(_net, "class")]
    diet_values = ["all", *Query.distinct(_net, "diet")]
    return class_values, diet_values, session


@app.cell
def _(class_values, diet_values, mo):
    class_tab = mo.ui.radio(options=class_values, value="all", inline=True, label="class")
    diet_tab = mo.ui.radio(options=diet_values, value="all", inline=True, label="diet")
    return class_tab, diet_tab


@app.cell
def _(Filters, class_tab, diet_tab):
    def chosen_filter():
        """The filter the tabs describe: every chosen key, nothing for ``all``."""
        chosen = [
            Filters.equal(key, tab.value) for key, tab in (("class", class_tab), ("diet", diet_tab))
            if tab.value != "all"
        ]
        if not chosen:
            return None
        return chosen[0] if len(chosen) == 1 else Filters.all_of(*chosen)

    return (chosen_filter,)


@app.cell
def _(RustworkxToGraphviz, graphviz_draw, io, mo):
    def draw(session, flt):
        """The net through the filter: kept tokens listed, hidden ones counted."""
        net = session["net"]

        def summarise(species):
            return f"{species.name} ({species.population})"

        node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(
            net, summarise, filter=flt,
        )
        image = graphviz_draw(session["pydigraph"], node_attr_fn=node_attr_fn, edge_attr_fn=edge_attr_fn, method="dot")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return mo.image(src=buffer.getvalue(), width=min(image.width, 1300))

    return (draw,)


@app.cell
async def _(
    NetOperations,
    Query,
    Runner,
    SetParam,
    autumn,
    chosen_filter,
    class_tab,
    diet_tab,
    draw,
    mo,
    reset_button,
    session,
    step_button,
):
    _ctx = session["ctx"]
    _net = _ctx.net
    # The switch only produces a command; the runner applies it between steps.
    if autumn.value != session["last_autumn"]:
        _ctx.inbox.put_nowait(SetParam("season", "Autumn" if autumn.value else "Summer"))
        session["last_autumn"] = autumn.value
    Runner.drain_inbox(_ctx)
    if step_button.value:
        await NetOperations.fire(_net, wait=True)

    _filter = chosen_filter()
    _matches = Query.matches(_net, _filter) if _filter is not None else Query.matches(_net)
    _total = sum(len(place.tokens) for place in _net.places)
    _banner = (
        f"**{_total - len(_matches)} tokens hidden by the filter** · {len(_matches)} shown"
        if _filter is not None else f"**No filter** · {_total} tokens"
    )
    _rows = [
        {"place": m.place, "id": m.token_id, "species": m.token.name, "class": m.token.class_,
         "diet": m.token.diet, "population": m.token.population}
        for m in _matches
    ]
    mo.vstack([
        mo.hstack([class_tab, diet_tab, autumn, step_button, reset_button], justify="start"),
        mo.md(f"{_banner} · season **{_net.params['season']}** · last landed: `{_net.last_landed}`"),
        draw(session, _filter),
        mo.md("**`Query.matches`**"),
        mo.ui.table(_rows, selection=None) if _rows else mo.md("_nothing matches_"),
    ])
    return


if __name__ == "__main__":
    app.run()
