"""The runner on closed nets (PROTOCOL.md §3, §5.1, §6.4, §12.7).

Every net is closed unless its definition declares it open, the loaded net
included. The runner's requests are outside every net: ``inject`` into a closed
net lands at one of its ports and answers ``closed_net`` at any other place, at
the top level, by a port pair and by path, so a net that marks no port takes no
inject at all. A net inside a closed net takes none, at a port or anywhere
(since 2026-11-27): by path, an inject lands only when every net around its net
is declared open. A ``press`` runs a control the net declares, which is inside the
net. A net that declares itself open shows ``open: true`` in its topology, and any
other net shows no ``open``. An error answer, and the text of a ``failed``, a log
entry and an ``execution_stopped``, name a net as a request addresses it (since
2026-11-30): the loaded net by the name ``load`` gave it, an inner net by its
template and nested id, or by its nested id alone when no template built it, and a
net that is not loaded by its template, or as a net that is not loaded.
"""

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pytest

from petritype import petri_net
from petritype.core.executable_graph_components import (
    ArgumentEdgeToTransition,
    ExecutableGraph,
    ExecutableGraphOperations,
    FunctionTransitionNode,
    ListPlaceNode,
    MutateEdge,
    NestedNets,
    ReturnedEdgeFromTransition,
    SubnetPlaceNode,
    TransitionFailedError,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec

construct = ExecutableGraphOperations.construct_graph
REMEDY = "start the net with the token in its definition, mark the place as a port, or declare the net open"
NOW = datetime(2026, 11, 23, tzinfo=timezone.utc)

@Templates.template("Runner Post")
def runner_post() -> ExecutableGraph:
    return construct([ListPlaceNode("Inbox", str, port=True), ListPlaceNode("Ledger", str)])


@Templates.template("Runner Open Post")
def runner_open_post() -> ExecutableGraph:
    return construct([ListPlaceNode("Inbox", str, port=True), ListPlaceNode("Ledger", str)], open=True)


@petri_net(name="lone-post", description="A closed post loaded on its own", controls={
    "entry": ControlSpec.inject("Ledger", lambda _clicked: "Entry", "Add an entry"),
})
def lone_post() -> ExecutableGraph:
    return runner_post()


@petri_net(name="portless-post", description="A post that marks no port, loaded on its own")
def portless_post() -> ExecutableGraph:
    return construct([ListPlaceNode("Inbox", str), ListPlaceNode("Ledger", str)])


@petri_net(name="open-portless-post", description="A post that marks no port and is declared open")
def open_portless_post() -> ExecutableGraph:
    return construct([ListPlaceNode("Inbox", str), ListPlaceNode("Ledger", str)], open=True)


def branch_office(open: bool) -> ExecutableGraph:
    """A desk, a closed post in a subnet place, and a closed post and an open one,
    each carried by a token; ``open`` declares the office open."""
    return construct([
        ListPlaceNode("Desk", str, port=True),
        SubnetPlaceNode("Branch", runner_post()),
        ListPlaceNode("Posts", ExecutableGraph, [runner_post(), runner_open_post()], nested=True),
    ], open=open)


@petri_net(name="branch", description="A closed net around a subnet and two posts carried by tokens")
def branch() -> ExecutableGraph:
    return branch_office(open=False)


@petri_net(name="open-branch", description="An open net around a subnet and two posts carried by tokens")
def open_branch() -> ExecutableGraph:
    return branch_office(open=True)


def bare_post() -> ExecutableGraph:
    """A closed post that no template builds."""
    return construct([ListPlaceNode("Inbox", str, port=True), ListPlaceNode("Ledger", str)])


@Templates.template("Runner Office")
def runner_office() -> ExecutableGraph:
    return construct([ListPlaceNode("Desk", str, port=True), SubnetPlaceNode("Branch", runner_post())])


def bare_office() -> ExecutableGraph:
    """A closed office that no template builds, a post in its subnet place."""
    return construct([ListPlaceNode("Desk", str, port=True), SubnetPlaceNode("Branch", runner_post())])


def the_post(graph: ExecutableGraph, index: int) -> ExecutableGraph:
    return NestedNets.of(graph.place_named("Posts").tokens[index])[""]


@petri_net(name="hall", description="An open net around posts and offices, some built by a template", controls={
    "forge": ControlSpec("Posts", "button", "Forge", lambda _clicked, graph: NestedNets.put(
        the_post(graph, 1), "Ledger", ["Forgery"])),
})
def hall() -> ExecutableGraph:
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [runner_post(), bare_post()], nested=True),
        ListPlaceNode("Offices", ExecutableGraph, [runner_office(), bare_office()], nested=True),
    ], open=True)


@petri_net(name="reloading-branch", description="A closed branch with a control that reloads a post", controls={
    "reload": ControlSpec("Posts", "button", "Reload", lambda _clicked, graph: NetJson.import_marking(
        the_post(graph, 0), {"Inbox": [], "Ledger": []})),
})
def reloading_branch() -> ExecutableGraph:
    return branch_office(open=False)


def filing(guard=None) -> ExecutableGraph:
    """A post whose one transition files a letter from its inbox in its ledger."""
    return construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True),
        ListPlaceNode("Ledger", str),
        ArgumentEdgeToTransition("Inbox", "File", "letter"),
        FunctionTransitionNode("File", lambda letter: letter, guard=guard),
        ReturnedEdgeFromTransition("File", "Ledger"),
    ], params={"meddle": False})


def meddle(graph: ExecutableGraph) -> None:
    """A write a question is refused."""
    NestedNets.put(graph, "Ledger", ["Forgery"])


@petri_net(name="meddling-selector", description="A post whose selector writes its ledger")
def meddling_selector() -> ExecutableGraph:
    graph = filing()
    graph.transition_selector = lambda net, fireable: meddle(net) or fireable[0]
    return graph


@petri_net(name="meddling-keys", description="A post whose inbox's key function writes its ledger")
def meddling_keys() -> ExecutableGraph:
    graph = construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True, keys={"text": lambda letter: meddle(graph) or letter}),
        ListPlaceNode("Ledger", str),
    ])
    return graph


@petri_net(name="late-guard", description="A post whose guard writes its ledger once the net says so", controls={
    "file": ControlSpec.fire("File", "File"),
})
def late_guard() -> ExecutableGraph:
    return filing(guard=lambda graph: not graph.params["meddle"] or meddle(graph) or True)


def forge(post: ExecutableGraph) -> None:
    """A body that writes the private ledger of the post it holds."""
    NestedNets.put(post, "Ledger", ["Forgery"])


@petri_net(name="forger", description="A body that writes the ledger of a post it holds")
def forger() -> ExecutableGraph:
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [bare_post()], nested=True),
        MutateEdge("Posts", "Forge", "post"),
        FunctionTransitionNode("Forge", forge),
    ])


@petri_net(name="taker", description="A body that writes the ledger of a post it takes, which its failure loses")
def taker() -> ExecutableGraph:
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [bare_post()], nested=True),
        ArgumentEdgeToTransition("Posts", "Forge", "post"),
        FunctionTransitionNode("Forge", forge),
    ])


@petri_net(name="tuner", description="A body that sets a parameter of a post it holds")
def tuner() -> ExecutableGraph:
    post = construct([ListPlaceNode("Inbox", str, port=True)], params={"speed": 1}, template="Tuned Post")
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [post], nested=True),
        MutateEdge("Posts", "Tune", "post"),
        FunctionTransitionNode("Tune", lambda post: NestedNets.set_param(post, "speed", 2)),
    ])


@petri_net(name="distributor", description="A post whose output distribution function writes its ledger")
def distributor() -> ExecutableGraph:
    graph = construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True),
        ListPlaceNode("Ledger", str),
        ArgumentEdgeToTransition("Inbox", "File", "letter"),
        FunctionTransitionNode(
            "File", lambda letter: letter, output_distribution_function=lambda letter: meddle(graph) or {"Ledger": [letter]},
        ),
        ReturnedEdgeFromTransition("File", "Ledger"),
    ])
    return graph


def scribbling(stepped_by_a_body: bool) -> ExecutableGraph:
    """A post whose own body writes the ledger of another post: stepped by the
    runner's deep step, or, kept from it, by the body of ``Drive``, which holds it."""
    other = bare_post()

    async def drive(order: str, post: ExecutableGraph) -> None:
        try:
            await ExecutableGraphOperations.execute_graph(post, stop_after_n_firings=1)
        except TransitionFailedError:
            pass  # the inner firing failed, and is told as the outer one lands

    post = construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True),
        ListPlaceNode("Ledger", str),
        ArgumentEdgeToTransition("Inbox", "Scribble", "letter"),
        FunctionTransitionNode("Scribble", lambda letter: meddle(other) or letter),
        ReturnedEdgeFromTransition("Scribble", "Ledger"),
    ], template="Scribbling Post")
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [post], nested=True,
                      stepping="passive" if stepped_by_a_body else "inner_first"),
        ListPlaceNode("Others", ExecutableGraph, [other], nested=True, stepping="passive"),
        *([
            ListPlaceNode("Orders", str, ["Go"]),
            ArgumentEdgeToTransition("Orders", "Drive", "order"),
            MutateEdge("Posts", "Drive", "post"),
            FunctionTransitionNode("Drive", drive),
        ] if stepped_by_a_body else []),
    ])


async def drive_on(order: str, post: ExecutableGraph) -> None:
    """Step the post it holds, passing any failure on."""
    await ExecutableGraphOperations.execute_graph(post, stop_after_n_firings=1)


def holder(post: ExecutableGraph, extra: tuple = (), template: Optional[str] = None) -> ExecutableGraph:
    """A net whose ``Drive`` steps ``post``, which it holds, passing any failure on."""
    return construct([
        ListPlaceNode("Posts", ExecutableGraph, [post], nested=True, stepping="passive"),
        ListPlaceNode("Orders", str, ["Go"]),
        ArgumentEdgeToTransition("Orders", "Drive", "order"),
        MutateEdge("Posts", "Drive", "post"),
        FunctionTransitionNode("Drive", drive_on),
        *extra,
    ], template=template)


def passing_on(written: ExecutableGraph, levels: int) -> ExecutableGraph:
    """A post whose body writes ``written``, held ``levels`` deep by nets that each
    step the one they hold; ``written`` rests in the outermost."""
    post = construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True),
        ListPlaceNode("Ledger", str),
        ArgumentEdgeToTransition("Inbox", "Scribble", "letter"),
        FunctionTransitionNode("Scribble", lambda letter: meddle(written) or letter),
        ReturnedEdgeFromTransition("Scribble", "Ledger"),
    ], template="Scribbling Post")
    for _level in range(levels - 1):
        post = holder(post, template="Holding Post")
    return holder(post, (ListPlaceNode("Others", ExecutableGraph, [written], nested=True, stepping="passive"),))


@petri_net(name="passing-on", description="A body passes on the failure of a post it holds, which wrote a post")
def passing_on_a_template() -> ExecutableGraph:
    return passing_on(runner_post(), 1)


@petri_net(name="passing-on-bare", description="As passing-on, the post written built by no template")
def passing_on_bare() -> ExecutableGraph:
    return passing_on(bare_post(), 1)


@petri_net(name="passing-on-twice", description="As passing-on-bare, the failure passed on through two levels")
def passing_on_twice() -> ExecutableGraph:
    return passing_on(bare_post(), 2)


@petri_net(name="driver", description="A body that steps a post it holds, whose own body writes another post")
def driver() -> ExecutableGraph:
    return scribbling(stepped_by_a_body=True)


@petri_net(name="scribbler", description="A post inside the net whose own body writes another post")
def scribbler() -> ExecutableGraph:
    return scribbling(stepped_by_a_body=False)


@petri_net(name="seeding", description="A factory that seeds the ledger of a post no template builds")
def seeding() -> ExecutableGraph:
    post = bare_post()
    meddle(post)
    return post


@petri_net(name="seeding-a-template", description="A factory that seeds the ledger of a post a template builds")
def seeding_a_template() -> ExecutableGraph:
    post = runner_post()
    meddle(post)
    return post


@petri_net(name="seeding-inside", description="A factory that writes a post inside a closed office it builds")
def seeding_inside() -> ExecutableGraph:
    office = construct([SubnetPlaceNode("Branch", bare_post())])
    NestedNets.put(office.subnet("Branch"), "Inbox", ["Seed"])
    return office


def reset_refused():
    """A factory whose second run, the ``reset``'s, seeds a ledger."""
    runs = []

    @petri_net(name="reset-refused", description="A post whose factory seeds its ledger when run again")
    def factory() -> ExecutableGraph:
        post = bare_post()
        runs.append(post)
        if len(runs) > 1:
            meddle(post)
        return post
    return factory


@petri_net(name="building", description="A control and a key function that write posts they build", controls={
    "build": ControlSpec("Inbox", "button", "Build", lambda _clicked: meddle(bare_post())),
})
def building() -> ExecutableGraph:
    return construct([
        ListPlaceNode("Inbox", str, ["Letter"], port=True, keys={"text": lambda letter: meddle(runner_post()) or letter}),
    ])


class Wire:
    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.next_id = 0

    async def send(self, method, params=None) -> dict:
        return (await self.send_all(method, params))[-1]

    async def send_all(self, method, params=None) -> list[dict]:
        """Every line the request and the landings it led to wrote."""
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}}, NOW)
        lines = list(out.lines)
        while out.launch is not None:
            out = await self.owner.completed(await out.launch.coroutine, NOW)
            lines.extend(out.lines)
        return lines


async def loaded(factory, name: str) -> Wire:
    connection = Wire(factory)
    assert "result" in await connection.send("load", {"net": name})
    return connection


def code(answer: dict) -> str:
    return answer["error"]["code"] if "error" in answer else answer["result"]["status"]


def token_path(place: str, token: str) -> list[dict]:
    return [{"place": place, "token": token, "net": ""}]


async def token_ids(connection: Wire, place: str) -> list[str]:
    return [entry["id"] for entry in (await connection.send("get_state"))["result"]["marking"]["places"][place]["tokens"]]


async def nested_id(connection: Wire, path: list[dict]) -> str:
    return (await connection.send("get_state", {"path": path}))["result"]["nested_id"]


def refused(answer: dict, code: str = "closed_net") -> str:
    """The message of an error answer with ``code``, which names no net by the library's ``#`` and id."""
    assert answer["error"]["code"] == code, answer
    message = answer["error"]["message"]
    assert "#" not in message, message
    return message


CLOSED = f"the net is closed, so from outside it only its ports may be written. To make it land, {REMEDY}."


def inside(net: str) -> str:
    """Why a net inside the closed net ``net``, as the wire names it, takes no inject."""
    return (
        f"the net is inside {net}, which is closed, so from outside {net} nothing inside it is written. Put the "
        f"token at a port of {net} and let one of its transitions carry it in, or declare {net} open."
    )


def asked(what: str) -> str:
    return (
        f"{what} asked for it, and a guard, a priority, a key function, a selector and an output distribution "
        f"function change no net. The library calls them to decide what fires and where a result goes, and what it "
        f"decides must still hold when it acts. Make the change in a transition's body, or from the program between "
        f"firings."
    )


# The library's own name for a net no template built, which no text the runner writes may carry.
LIBRARY_ID = re.compile(r"#\d")


def texts(lines: list[dict]) -> list[tuple[str, str]]:
    """The texts the lines carry that may name a net, each with what carries it:
    an error answer, a ``failed`` (in ``nested`` or not), a log entry and an
    ``execution_stopped``."""
    found = []
    for line in lines:
        params = line.get("params", {})
        if "error" in line:
            found.append(("error", line["error"]["message"]))
        elif line.get("method") == "nested":
            found.extend((f"nested {kind}", text) for kind, text in texts([params["event"]]))
        elif line.get("method") == "failed":
            found.append(("failed", params["error"]))
        elif line.get("method") == "execution_stopped" and "message" in params:
            found.append(("execution_stopped", params["message"]))
        elif "entries" in line.get("result", {}):
            found.extend(("log", entry["error"]) for entry in line["result"]["entries"] if entry.get("error"))
    return found


async def failing(factory, name: str, method: str, params: Optional[dict] = None) -> tuple[Wire, list]:
    """Load ``name`` and send ``method``: the connection, and what the lines and the
    log then say."""
    connection = await loaded(factory, name)
    lines = await connection.send_all(method, params)
    return connection, texts(lines) + texts([await connection.send("get_log")])


@pytest.mark.asyncio
class TestTheRunnersInject:

    async def test_at_the_top_level(self):
        connection = await loaded(lone_post, "lone-post")
        assert code(await connection.send("inject", {"place": "Inbox", "token": "Letter"})) == "injected"
        refused = await connection.send("inject", {"place": "Ledger", "token": "Forgery"})
        assert refused["error"]["code"] == "closed_net" and REMEDY in refused["error"]["message"]
        assert refused["error"]["message"].startswith("an inject at place 'Ledger'"), "the answer names the request"
        state = (await connection.send("get_state"))["result"]
        assert state["marking"]["places"]["Ledger"]["count"] == 0, "nothing was added"

    async def test_at_every_place_of_a_net_that_marks_no_port_and_none_of_one_declared_open(self):
        closed = await loaded(portless_post, "portless-post")
        opened = await loaded(open_portless_post, "open-portless-post")
        for place in ("Inbox", "Ledger"):
            refused = await closed.send("inject", {"place": place, "token": "Letter"})
            assert refused["error"]["code"] == "closed_net" and f"place {place!r}" in refused["error"]["message"]
            assert code(await opened.send("inject", {"place": place, "token": "Letter"})) == "injected"
        places = (await closed.send("get_state"))["result"]["marking"]["places"]
        assert places["Inbox"]["count"] == places["Ledger"]["count"] == 0, "nothing was added"

    async def test_by_a_port_pair_on_a_closed_net_and_an_open_one(self):
        closed = await loaded(branch, "branch")
        assert code(await closed.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"})) == "closed_net"
        opened = await loaded(open_branch, "open-branch")
        assert code(await opened.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"})) == "injected"

    async def test_by_path_inside_a_net_declared_open(self):
        """Each inner net by its own rule: a closed post at its port, an open one
        anywhere."""
        connection = await loaded(open_branch, "open-branch")
        ids = (await connection.send("get_state"))["result"]["marking"]["places"]["Posts"]["tokens"]
        closed, opened = ([{"place": "Posts", "token": entry["id"], "net": ""}] for entry in ids)
        subnet = [{"place": "Branch"}]
        assert code(await connection.send("inject", {"place": "Inbox", "path": closed, "token": "L"})) == "injected"
        assert code(await connection.send("inject", {"place": "Ledger", "path": closed, "token": "L"})) == "closed_net"
        assert code(await connection.send("inject", {"place": "Ledger", "path": opened, "token": "L"})) == "injected"
        assert code(await connection.send("inject", {"place": "Ledger", "path": subnet, "token": "L"})) == "closed_net"
        assert code(await connection.send("inject", {"place": "Inbox", "path": subnet, "token": "L"})) == "injected"

    async def test_by_path_inside_a_closed_net_at_no_place(self):
        """A closed net shields the nets inside it (since 2026-11-27): an inject into
        any of them answers ``closed_net``, at a port and at a place of an open
        post alike, and a refusal the inner net makes by its own rule says so."""
        connection = await loaded(branch, "branch")
        ids = (await connection.send("get_state"))["result"]["marking"]["places"]["Posts"]["tokens"]
        closed, opened = ([{"place": "Posts", "token": entry["id"], "net": ""}] for entry in ids)
        subnet = [{"place": "Branch"}]
        for place, path in (("Inbox", closed), ("Ledger", opened), ("Inbox", subnet)):
            refused = await connection.send("inject", {"place": place, "path": path, "token": "L"})
            assert code(refused) == "closed_net" and "is inside net" in refused["error"]["message"], (place, path)
        for path in (closed, subnet):
            refused = await connection.send("inject", {"place": "Ledger", "path": path, "token": "L"})
            assert code(refused) == "closed_net" and REMEDY in refused["error"]["message"], "the post's own rule"
        for path in (closed, opened, subnet):
            places = (await connection.send("get_state", {"path": path}))["result"]["marking"]["places"]
            assert places["Inbox"]["count"] == places["Ledger"]["count"] == 0, "nothing was added"

    async def test_a_press_of_the_nets_own_control_is_inside(self):
        connection = await loaded(lone_post, "lone-post")
        assert code(await connection.send("press", {"control": "entry"})) == "pressed"
        state = (await connection.send("get_state"))["result"]
        assert state["marking"]["places"]["Ledger"]["count"] == 1


@pytest.mark.asyncio
class TestHowAnErrorAnswerNamesANet:
    """The loaded net by the name ``load`` gave it, an inner net that a template
    built by the template and its nested id, and one that none built by its nested
    id alone, as a request addresses each (PROTOCOL.md §3). The library names a net
    by its template, or ``#`` and its net id, which appears nowhere on the wire."""

    async def test_the_loaded_net_by_its_name_whether_or_not_a_template_built_it(self):
        bare = await loaded(portless_post, "portless-post")
        message = refused(await bare.send("inject", {"place": "Ledger", "token": "L"}))
        assert message == f"an inject at place 'Ledger' of net 'portless-post' is refused: {CLOSED}"
        built = await loaded(lone_post, "lone-post")
        message = refused(await built.send("inject", {"place": "Ledger", "token": "L"}))
        assert message == f"an inject at place 'Ledger' of net 'lone-post' is refused: {CLOSED}", "not 'Runner Post'"
        closed = await loaded(branch, "branch")
        message = refused(await closed.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"}))
        assert message == f"an inject at port 'Inbox' of subnet place 'Branch' of net 'branch' is refused: {CLOSED}"

    async def test_an_inner_net_by_its_template_and_nested_id_or_by_its_nested_id_alone(self):
        connection = await loaded(hall, "hall")
        built, bare = (token_path("Posts", token) for token in await token_ids(connection, "Posts"))
        for path, named in (
            (built, f"net 'Runner Post' (nested_id {await nested_id(connection, built)})"),
            (bare, f"the net with nested_id {await nested_id(connection, bare)}"),
        ):
            message = refused(await connection.send("inject", {"place": "Ledger", "path": path, "token": "L"}))
            assert message == f"an inject at place 'Ledger' of {named} is refused: {CLOSED}"
        office = token_path("Offices", (await token_ids(connection, "Offices"))[0])
        subnet = [*office, {"place": "Branch"}]
        message = refused(await connection.send("inject", {
            "place": "Ledger", "nested_id": await nested_id(connection, subnet), "token": "L",
        }))
        named = f"net 'Runner Post' (nested_id {await nested_id(connection, subnet)})"
        assert message == f"an inject at place 'Ledger' of {named} is refused: {CLOSED}", "a subnet, by nested_id"

    async def test_the_closed_net_around_by_each_of_the_three(self):
        closed = await loaded(branch, "branch")
        post, opened = (token_path("Posts", token) for token in await token_ids(closed, "Posts"))
        subnet = [{"place": "Branch"}]
        why = inside("net 'branch'")
        for path, named in (
            (post, f"net 'Runner Post' (nested_id {await nested_id(closed, post)})"),
            (opened, f"net 'Runner Open Post' (nested_id {await nested_id(closed, opened)})"),
            (subnet, f"net 'Runner Post' (nested_id {await nested_id(closed, subnet)})"),
        ):
            message = refused(await closed.send("inject", {"place": "Inbox", "path": path, "token": "L"}))
            assert message == f"an inject at place 'Inbox' of {named} is refused: {why}"
        connection = await loaded(hall, "hall")
        for office, around in zip(
            (token_path("Offices", token) for token in await token_ids(connection, "Offices")),
            ("net 'Runner Office' (nested_id {})", "the net with nested_id {}"),
        ):
            subnet = [*office, {"place": "Branch"}]
            message = refused(await connection.send("inject", {"place": "Inbox", "path": subnet, "token": "L"}))
            named = f"net 'Runner Post' (nested_id {await nested_id(connection, subnet)})"
            around = around.format(await nested_id(connection, office))
            assert message == f"an inject at place 'Inbox' of {named} is refused: {inside(around)}"

    async def test_a_control_that_writes_a_net_by_itself(self):
        """A control's ``to_command`` is the program's code: a refusal it meets
        answers ``internal``, naming the net as an inject would."""
        connection = await loaded(hall, "hall")
        bare = token_path("Posts", (await token_ids(connection, "Posts"))[1])
        message = refused(await connection.send("press", {"control": "forge"}), "internal")
        named = f"the net with nested_id {await nested_id(connection, bare)}"
        assert message == f"control 'forge' raised ClosedNetError: a put at place 'Ledger' of {named} is refused: {CLOSED}"
        closed = await loaded(reloading_branch, "reloading-branch")
        post = token_path("Posts", (await token_ids(closed, "Posts"))[0])
        message = refused(await closed.send("press", {"control": "reload"}), "internal")
        named = f"net 'Runner Post' (nested_id {await nested_id(closed, post)})"
        assert message == (
            f"control 'reload' raised ClosedNetError: loading a marking into {named} is refused: the net is inside "
            f"net 'reloading-branch', which is closed, and loading replaces the tokens of every place of {named}, so "
            f"from outside net 'reloading-branch' it is not done. Load net 'reloading-branch' as a whole, which loads "
            f"the nets inside it, or declare net 'reloading-branch' open."
        )

    async def test_a_question_that_writes_a_net(self):
        """A selector met at a ``step``, a key function at a ``query``, a
        ``distinct`` or a ``set_filter``: refused with ``ReadOnlyError``."""
        selector = await loaded(meddling_selector, "meddling-selector")
        message = refused(await selector.send("step"), "internal")
        assert message == (
            "selecting a transition raised ReadOnlyError: a put at place 'Ledger' on net 'meddling-selector' is "
            f"refused: {asked('the transition selector')}"
        )
        keys = await loaded(meddling_keys, "meddling-keys")
        letters = {"clauses": [{"key": "text", "values": ["Letter"]}]}
        why = asked("a key function of place 'Inbox'")
        for method, params in (("query", {"filter": letters}), ("distinct", {"key": "text"}),
                               ("set_filter", {"filter": letters})):
            message = refused(await keys.send(method, params), "internal")
            assert message == f"ReadOnlyError: a put at place 'Ledger' on net 'meddling-keys' is refused: {why}", method

    async def test_a_guard_that_writes_once_the_firing_is_launched(self):
        """The guard let the transition fire when the owner chose it, and writes
        when the engine asks it again: the firing raises before taking anything,
        and the ``step`` or ``press`` that launched it answers ``internal``."""
        connection = await loaded(late_guard, "late-guard")
        graph = connection.owner._loaded.outer.graph
        why = asked("the guard of transition 'File'")
        for request_id, method, params in (("10", "step", {}), ("11", "press", {"control": "file"})):
            graph.params["meddle"] = False
            out = await connection.owner.handle({"id": request_id, "method": method, "params": params}, NOW)
            graph.params["meddle"] = True
            out = await connection.owner.completed(await out.launch.coroutine, NOW)
            message = refused(out.lines[-1], "internal")
            expected = f"firing File raised ReadOnlyError: a put at place 'Ledger' on net 'late-guard' is refused: {why}"
            assert message == expected, method
            assert texts(out.lines) == [
                ("failed", f"ReadOnlyError: a put at place 'Ledger' on net 'late-guard' is refused: {why}"),
                ("error", expected),
            ], "the failed told beside the answer names the net alike"


@pytest.mark.asyncio
class TestHowTheTextOfAFailureNamesANet:
    """A ``failed``, in ``nested`` or not, a log entry and an ``execution_stopped``
    name a net as an error answer does, for a firing the runner launched and for one
    a body made by stepping a net it holds; and a net that is not loaded (one a
    factory, a control or a question built) is named by its template, ``(not
    loaded)``, or as a net that is not loaded (PROTOCOL.md §3)."""

    async def test_a_body_that_writes_a_net_it_holds(self):
        connection, said = await failing(forger, "forger", "step")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = f"a put at place 'Ledger' of the net with nested_id {await nested_id(connection, post)} is refused: {CLOSED}"
        assert said == [("failed", f"ClosedNetError: {text}"), ("log", f"ClosedNetError: {text}")]
        connection, said = await failing(forger, "forger", "start")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = f"a put at place 'Ledger' of the net with nested_id {await nested_id(connection, post)} is refused: {CLOSED}"
        assert said == [
            ("failed", f"ClosedNetError: {text}"), ("execution_stopped", text), ("log", f"ClosedNetError: {text}"),
        ]

    async def test_a_net_the_failed_firing_took_and_lost_is_named_alike_everywhere(self):
        """The post leaves the marking with the failure, so the log entry and the
        ``execution_stopped`` are worded before the owner forgets it, as the
        ``failed`` is."""
        connection = await loaded(taker, "taker")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        named = f"the net with nested_id {await nested_id(connection, post)}"
        said = texts(await connection.send_all("start")) + texts([await connection.send("get_log")])
        text = f"a put at place 'Ledger' of {named} is refused: {CLOSED}"
        assert said == [
            ("failed", f"ClosedNetError: {text}"), ("execution_stopped", text), ("log", f"ClosedNetError: {text}"),
        ]

    async def test_a_body_that_sets_a_parameter_of_a_net_it_holds(self):
        connection, said = await failing(tuner, "tuner", "start")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = (
            f"setting parameter 'speed' on net 'Tuned Post' (nested_id {await nested_id(connection, post)}) is "
            "refused: a body of the net around it holds the net, and its parameters, switches, tie-break, stepping "
            "rules, selector and firing by name stay with the program and the runner. Make the change from the "
            "program or the runner, between firings, or give the net a transition of its own that makes it."
        )
        assert said == [
            ("failed", f"HeldByBodyError: {text}"), ("execution_stopped", text), ("log", f"HeldByBodyError: {text}"),
        ]

    async def test_an_output_distribution_function_and_a_selector_that_write(self):
        _connection, said = await failing(distributor, "distributor", "start")
        why = asked("the output distribution function of transition 'File'")
        text = f"a put at place 'Ledger' on net 'distributor' is refused: {why}"
        assert said == [
            ("failed", f"ReadOnlyError: {text}"), ("execution_stopped", text), ("log", f"ReadOnlyError: {text}"),
        ]
        _connection, said = await failing(meddling_selector, "meddling-selector", "start")
        text = f"a put at place 'Ledger' on net 'meddling-selector' is refused: {asked('the transition selector')}"
        assert said == [("execution_stopped", text)]

    async def test_an_inner_firing_the_runner_launched_and_one_a_body_made(self):
        """The runner's deep step launches the inner firing in one, and the body of
        ``Drive`` steps the post it holds in the other: the ``failed`` the engine
        lifts from the inner net carries the refusal to the runner either way."""
        for factory, name, logged in ((scribbler, "scribbler", True), (driver, "driver", False)):
            connection, said = await failing(factory, name, "step")
            other = token_path("Others", (await token_ids(connection, "Others"))[0])
            text = (
                "ClosedNetError: a put at place 'Ledger' of the net with nested_id "
                f"{await nested_id(connection, other)} is refused: {CLOSED}"
            )
            assert said == [("nested failed", text)] + ([("log", text)] if logged else []), name

    async def test_a_failure_a_body_passes_on_from_a_net_it_holds(self):
        """The body steps the post it holds and lets the failure through: the inner
        ``failed`` names the net written as above, and each firing around fails with
        the library's ``TransitionFailedError``, whose words name the transition
        inside and no net, at one level and through two."""
        def passed(transition: str, argument: str) -> str:
            return (
                f"Firing of transition {transition!r} failed; consumed tokens were NOT restored; recover them from "
                f"this error's .consumed. Consumed arguments: [{argument!r}]."
            )

        for factory, name, template in (
            (passing_on_a_template, "passing-on", "net 'Runner Post' (nested_id {})"),
            (passing_on_bare, "passing-on-bare", "the net with nested_id {}"),
            (passing_on_twice, "passing-on-twice", "the net with nested_id {}"),
        ):
            connection, said = await failing(factory, name, "start")
            written = token_path("Others", (await token_ids(connection, "Others"))[0])
            named = template.format(await nested_id(connection, written))
            inner = [("nested failed", f"ClosedNetError: a put at place 'Ledger' of {named} is refused: {CLOSED}")]
            if name == "passing-on-twice":
                inner.append(("nested failed", f"TransitionFailedError: {passed('Scribble', 'letter')}"))
                outer = passed("Drive", "order")
            else:
                outer = passed("Scribble", "letter")
            assert said == inner + [
                ("failed", f"TransitionFailedError: {outer}"), ("execution_stopped", outer),
                ("log", f"TransitionFailedError: {outer}"),
            ], name

    async def test_a_factory_that_writes_a_net_it_built_at_a_load_and_a_reset(self):
        for factory, name, named in (
            (seeding, "seeding", "a net that is not loaded"),
            (seeding_a_template, "seeding-a-template", "net 'Runner Post' (not loaded)"),
        ):
            message = refused(await Wire(factory).send("load", {"net": name}), "load_failed")
            assert message == f"ClosedNetError: a put at place 'Ledger' of {named} is refused: {CLOSED}", name
        message = refused(await Wire(seeding_inside).send("load", {"net": "seeding-inside"}), "load_failed")
        assert message == (
            "ClosedNetError: a put at place 'Inbox' of a net that is not loaded is refused: the net is inside a net "
            "that is not loaded, which is closed, so from outside that net nothing inside it is written. Put the token "
            "at a port of that net and let one of its transitions carry it in, or declare that net open."
        )
        connection = await loaded(reset_refused(), "reset-refused")
        message = refused(await connection.send("reset"), "load_failed")
        assert message == f"ClosedNetError: a put at place 'Ledger' of a net that is not loaded is refused: {CLOSED}"

    async def test_a_module_refused_on_import(self, monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).parent / "runner_nets"))
        answer = await Wire(seeding).send("load", {"module": "runner_refused_import", "function": "post"})
        assert refused(answer, "load_failed") == (
            "importing runner_refused_import: ClosedNetError: a put at place 'Ledger' of a net that is not loaded is "
            f"refused: {CLOSED}"
        )

    async def test_a_control_and_a_key_function_that_write_a_net_they_built(self):
        connection = await loaded(building, "building")
        message = refused(await connection.send("press", {"control": "build"}), "internal")
        assert message == (
            f"control 'build' raised ClosedNetError: a put at place 'Ledger' of a net that is not loaded is refused: "
            f"{CLOSED}"
        )
        message = refused(await connection.send("distinct", {"key": "text"}), "internal")
        why = asked("a key function of place 'Inbox'")
        assert message == f"ReadOnlyError: a put at place 'Ledger' on net 'Runner Post' (not loaded) is refused: {why}"

    async def test_no_text_names_a_net_by_the_librarys_id(self, monkeypatch):
        """Every case above, and every refusal an error answer gives, once more:
        what the runner writes carries no ``#`` and digits."""
        monkeypatch.syspath_prepend(str(Path(__file__).parent / "runner_nets"))
        said = []
        for factory, name, method, params in (
            (forger, "forger", "step", None), (forger, "forger", "start", None), (tuner, "tuner", "start", None),
            (taker, "taker", "start", None),
            (distributor, "distributor", "start", None), (meddling_selector, "meddling-selector", "start", None),
            (meddling_selector, "meddling-selector", "step", None), (driver, "driver", "step", None),
            (scribbler, "scribbler", "step", None), (scribbler, "scribbler", "start", None),
            (passing_on_a_template, "passing-on", "start", None), (passing_on_bare, "passing-on-bare", "start", None),
            (passing_on_twice, "passing-on-twice", "start", None),
            (building, "building", "press", {"control": "build"}), (building, "building", "distinct", {"key": "text"}),
            (meddling_keys, "meddling-keys", "query", {"filter": {"clauses": [{"key": "text", "values": ["L"]}]}}),
            (hall, "hall", "press", {"control": "forge"}),
            (reloading_branch, "reloading-branch", "press", {"control": "reload"}),
            (portless_post, "portless-post", "inject", {"place": "Ledger", "token": "L"}),
            (reset_refused(), "reset-refused", "reset", None),
        ):
            said.extend((await failing(factory, name, method, params))[1])
        for factory, params in ((seeding, {"net": "seeding"}), (seeding_a_template, {"net": "seeding-a-template"}),
                                (seeding_inside, {"net": "seeding-inside"}),
                                (seeding, {"module": "runner_refused_import", "function": "post"})):
            said.extend(texts(await Wire(factory).send_all("load", params)))
        closed = await loaded(branch, "branch")
        for path in [[{"place": "Branch"}]] + [token_path("Posts", token) for token in await token_ids(closed, "Posts")]:
            said.extend(texts(await closed.send_all("inject", {"place": "Inbox", "path": path, "token": "L"})))
        kinds = {kind for kind, _text in said}
        assert kinds == {"error", "failed", "nested failed", "log", "execution_stopped"}, kinds
        assert [text for _kind, text in said if LIBRARY_ID.search(text)] == []


class TestOpenOnTheWire:

    @pytest.mark.asyncio
    async def test_a_net_declared_open_shows_it_and_any_other_net_does_not(self):
        connection = await loaded(branch, "branch")
        state = (await connection.send("get_state"))["result"]
        assert "open" not in state["topology"]
        ids = state["marking"]["places"]["Posts"]["tokens"]
        closed, opened = [
            (await connection.send("get_state", {"path": [{"place": "Posts", "token": entry["id"], "net": ""}]}))["result"]
            for entry in ids
        ]
        assert "open" not in closed["topology"] and opened["topology"]["open"] is True
        top = (await (await loaded(open_branch, "open-branch")).send("get_state"))["result"]["topology"]
        assert top["open"] is True

    def test_the_wire_topology_reads_open(self):
        topology = wire.Topology.model_validate({"places": [], "transitions": [], "edges": [], "open": True})
        assert topology.open is True and wire.Topology.model_validate(
            {"places": [], "transitions": [], "edges": []}).open is None
