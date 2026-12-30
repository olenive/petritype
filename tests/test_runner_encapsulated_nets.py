"""The runner on encapsulated nets (PROTOCOL.md §3, §5.1, §6.4, §12.7).

Every net is encapsulated unless its definition declares it exposed, the loaded net
included. The runner's requests are outside every net: ``inject`` into an encapsulated
net lands at one of its ports and answers ``encapsulated_net`` at any other place, at
the top level, by a port pair and by path, so a net that marks no port takes no
inject at all. A net inside an encapsulated net takes none, at a port or anywhere:
by path, an inject lands only when every net around its net
is declared exposed. A ``press`` runs a control the net declares, which is inside the
net. A net that declares itself exposed shows ``exposed: true`` in its topology, and any
other net shows no ``exposed``. An error answer, and the text of a ``failed``, a log
entry and an ``execution_stopped``, name a net as a request addresses it: the
loaded net by the name ``load`` gave it, an inner net by its
template and nested id, or by its nested id alone when no template built it, and a
net that is not loaded by its template, or as a net that is not loaded.
"""

import re
from pathlib import Path
from typing import Optional

import pytest

from petritype import ExternalState, Guard, Guards, PassOn, Placement, Placements, Selector, Selectors, petri_net
from petritype.core.net_components import (
    Key,
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    SubnetPlace,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec
from firing_helpers import fire_and_land

construct = NetOperations.build
REMEDY = "start the net with the token in its definition, mark the place as a port, or declare the net exposed"

@Templates.template("Runner Post")
def runner_post() -> Net:
    return construct([Place("Inbox", str, port=True), Place("Ledger", str)])


@Templates.template("Runner Exposed Post")
def runner_exposed_post() -> Net:
    return construct([Place("Inbox", str, port=True), Place("Ledger", str)], exposed=True)


@petri_net(name="lone-post", description="An encapsulated post loaded on its own", controls={
    "entry": ControlSpec.inject("Ledger", lambda _clicked: "Entry", "Add an entry"),
})
def lone_post() -> Net:
    return runner_post()


@petri_net(name="portless-post", description="A post that marks no port, loaded on its own")
def portless_post() -> Net:
    return construct([Place("Inbox", str), Place("Ledger", str)])


@petri_net(name="exposed-portless-post", description="A post that marks no port and is declared exposed")
def exposed_portless_post() -> Net:
    return construct([Place("Inbox", str), Place("Ledger", str)], exposed=True)


def branch_office(exposed: bool) -> Net:
    """A desk, an encapsulated post in a subnet place, and an encapsulated post and an exposed one,
    each carried by a token; ``exposed`` declares the office exposed."""
    return construct([
        Place("Desk", str, port=True),
        SubnetPlace("Branch", runner_post()),
        Place("Posts", Net, [runner_post(), runner_exposed_post()], nested=True),
    ], exposed=exposed)


@petri_net(name="branch", description="An encapsulated net around a subnet and two posts carried by tokens")
def branch() -> Net:
    return branch_office(exposed=False)


@petri_net(name="exposed-branch", description="An exposed net around a subnet and two posts carried by tokens")
def exposed_branch() -> Net:
    return branch_office(exposed=True)


def bare_post() -> Net:
    """An encapsulated post that no template builds."""
    return construct([Place("Inbox", str, port=True), Place("Ledger", str)])


@Templates.template("Runner Office")
def runner_office() -> Net:
    return construct([Place("Desk", str, port=True), SubnetPlace("Branch", runner_post())])


def bare_office() -> Net:
    """An encapsulated office that no template builds, a post in its subnet place."""
    return construct([Place("Desk", str, port=True), SubnetPlace("Branch", runner_post())])


def the_post(net: Net, index: int) -> Net:
    return NestedNets.of(net.place_named("Posts").tokens[index])[""]


@petri_net(name="hall", description="An exposed net around posts and offices, some built by a template", controls={
    "forge": ControlSpec("Posts", "button", "Forge", lambda _clicked, net: NestedNets.put(
        the_post(net, 1), "Ledger", ["Forgery"])),
})
def hall() -> Net:
    return construct([
        Place("Posts", Net, [runner_post(), bare_post()], nested=True),
        Place("Offices", Net, [runner_office(), bare_office()], nested=True),
    ], exposed=True)


@petri_net(name="reloading-branch", description="An encapsulated branch with a control that reloads a post", controls={
    "reload": ControlSpec("Posts", "button", "Reload", lambda _clicked, net: NetJson.import_marking(
        the_post(net, 0), {"Inbox": [], "Ledger": []})),
})
def reloading_branch() -> Net:
    return branch_office(exposed=False)


def filing(
    guard: Optional[Guard] = None, selector: Optional[Selector] = None,
    reads_external_state: Optional[ExternalState] = None,
) -> Net:
    """A post whose one transition files a letter from its inbox in its ledger."""
    return construct([
        Place("Inbox", str, ["Letter"], port=True),
        Place("Ledger", str),
        Transition(
            "File", lambda letter: letter, guard=guard, reads_external_state=reads_external_state,
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("ledger", "Ledger")],
        ),
    ], transition_selector=selector)


def meddle(net: Net) -> None:
    """A write a question is refused."""
    NestedNets.put(net, "Ledger", ["Forgery"])


@petri_net(name="meddling-selector", description="A post whose selector writes its ledger")
def meddling_selector() -> Net:
    def meddling(names: list[str]) -> str:
        meddle(net)
        return names[0]

    net = filing(selector=Selectors.function(meddling))
    return net


@petri_net(name="meddling-keys", description="A post whose inbox's key function writes its ledger")
def meddling_keys() -> Net:
    """The key function writes once the net is built: while the place is built it
    is asked of the letter too, and one that raises refuses it."""
    built: list[Net] = []
    net = construct([
        Place("Inbox", str, ["Letter"], port=True,
              keys={"text": Key(lambda letter: (built and meddle(built[0])) or letter, kind=str)}),
        Place("Ledger", str),
    ])
    built.append(net)
    return net


LATE = {"armed": False, "asked": 0, "writes_at": 2}  # set by the test of ``late_guard``


@petri_net(name="late-guard", description="A post whose guard writes its ledger at its last asking", controls={
    "file": ControlSpec.fire("File", "File"),
})
def late_guard() -> Net:
    """While the test has it armed, the guard counts its askings and writes its
    ledger at the one the test names, the last before the launch: a ``fire``, a
    ``step``, a ``fire`` by name and a ``press`` ask it once each, to find what they
    launch. It reads its counter, which the net does not hold, so its transition is
    marked so, and is asked again at each choice."""
    def writes_at_the_named_asking(letter: str) -> bool:
        if LATE["armed"]:
            LATE["asked"] += 1
            if LATE["asked"] >= LATE["writes_at"]:
                meddle(net)
        return True

    net = filing(
        guard=Guards.function(writes_at_the_named_asking),
        reads_external_state=ExternalState(what="how often the guard was asked"),
    )
    return net


def forge(post: Net) -> None:
    """A transition function that writes the private ledger of the post it holds."""
    NestedNets.put(post, "Ledger", ["Forgery"])


def forge_and_pass_on(post: Net) -> PassOn[Net]:
    """``forge``, then pass the post on back to its place."""
    forge(post)
    return PassOn(post)


@petri_net(name="forger", description="A transition function that writes the ledger of a post it takes and passes on")
def forger() -> Net:
    return construct([
        Place("Posts", Net, [bare_post()], nested=True),
        Transition("Forge", forge_and_pass_on, inputs=[Arcs.take("post", "Posts")],
                   outputs=[Arcs.output("post", "Posts", passes_on="post")]),
    ])


@petri_net(name="taker", description="A transition function that writes the ledger of a post it takes, which its failure loses")
def taker() -> Net:
    return construct([
        Place("Posts", Net, [bare_post()], nested=True),
        Transition("Forge", forge, inputs=[Arcs.take("post", "Posts")]),
    ])


def tune(post: Net) -> PassOn[Net]:
    """A transition function that sets a parameter of the post it holds and passes the post on."""
    NestedNets.set_param(post, "speed", 2)
    return PassOn(post)


@petri_net(name="tuner", description="A transition function that sets a parameter of a post it holds")
def tuner() -> Net:
    post = construct([Place("Inbox", str, port=True)], params={"speed": 1}, template="Tuned Post")
    return construct([
        Place("Posts", Net, [post], nested=True),
        Transition(
            "Tune", tune, inputs=[Arcs.take("post", "Posts")], outputs=[Arcs.output("post", "Posts", passes_on="post")],
        ),
    ])


@petri_net(name="placing-post", description="A post whose placement function writes its ledger")
def placing_post() -> Net:
    net = construct([
        Place("Inbox", str, ["Letter"], port=True),
        Place("Ledger", str),
        Transition(
            "File", lambda letter: letter, placement_function=Placements.function(
                lambda letter: meddle(net) or Placement([("ledger", letter)]), name="file_letter",
            ),
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("ledger", "Ledger")],
        ),
    ])
    return net


@petri_net(name="scribbler", description="A post inside the net whose own transition function writes another post")
def scribbler() -> Net:
    """The runner's ``fire`` fires the post's ``Scribble``, which writes the ledger
    of another post."""
    other = bare_post()
    post = construct([
        Place("Inbox", str, ["Letter"], port=True),
        Place("Ledger", str),
        Transition(
            "Scribble", lambda letter: meddle(other) or letter,
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("ledger", "Ledger")],
        ),
    ], template="Scribbling Post")
    return construct([
        Place("Posts", Net, [post], nested=True),
        Place("Others", Net, [other], nested=True, stepping="passive"),
    ])


@petri_net(name="peeker", description="A post inside the net whose own transition function reads another post")
def peeker() -> Net:
    """The runner's ``fire`` fires the post's ``Peek``, which reads the marking of
    another post."""
    other = bare_post()
    post = construct([
        Place("Inbox", str, ["Letter"], port=True),
        Place("Ledger", str),
        Transition(
            "Peek", lambda letter: other.export_marking() and letter,
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("ledger", "Ledger")],
        ),
    ], template="Peeking Post")
    return construct([
        Place("Posts", Net, [post], nested=True),
        Place("Others", Net, [other], nested=True, stepping="passive"),
    ])


async def drive(order: str, post: Net) -> PassOn[Net]:
    """Fire the post it took, which a transition function may not do, and pass the post on."""
    await fire_and_land(post, times=1)
    return PassOn(post)


@petri_net(name="driver", description="A transition function that fires a post it took, which is refused")
def driver() -> Net:
    return construct([
        Place("Posts", Net, [filing()], nested=True, stepping="passive"),
        Place("Orders", str, ["Go"]),
        Transition(
            "Drive", drive,
            inputs=[Arcs.take("order", "Orders"), Arcs.take("post", "Posts")],
            outputs=[Arcs.output("post", "Posts", passes_on="post")],
        ),
    ])


@petri_net(name="seeding", description="A factory that seeds the ledger of a post no template builds")
def seeding() -> Net:
    post = bare_post()
    meddle(post)
    return post


@petri_net(name="seeding-a-template", description="A factory that seeds the ledger of a post a template builds")
def seeding_a_template() -> Net:
    post = runner_post()
    meddle(post)
    return post


@petri_net(name="seeding-inside", description="A factory that writes a post inside an encapsulated office it builds")
def seeding_inside() -> Net:
    office = construct([SubnetPlace("Branch", bare_post())])
    NestedNets.put(office.subnet("Branch"), "Inbox", ["Seed"])
    return office


def reset_refused():
    """A factory whose second run, the ``reset``'s, seeds a ledger."""
    runs = []

    @petri_net(name="reset-refused", description="A post whose factory seeds its ledger when run again")
    def factory() -> Net:
        post = bare_post()
        runs.append(post)
        if len(runs) > 1:
            meddle(post)
        return post
    return factory


@petri_net(name="building", description="A control and a key function that write posts they build", controls={
    "build": ControlSpec("Inbox", "button", "Build", lambda _clicked: meddle(bare_post())),
})
def building() -> Net:
    """The key function writes once the net is built, as in ``meddling_keys``."""
    built: list[bool] = []
    net = construct([
        Place("Inbox", str, ["Letter"], port=True,
              keys={"text": Key(lambda letter: (built and meddle(runner_post())) or letter, kind=str)}),
    ])
    built.append(True)
    return net


class Wire:
    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.next_id = 0

    async def send(self, method, params=None) -> dict:
        """The answer to the request, once every launch it led to has landed."""
        lines = await self.send_all(method, params)
        [answer] = [line for line in lines if line.get("id") == str(self.next_id)]
        return answer

    async def send_all(self, method, params=None) -> list[dict]:
        """Every line the request and the landings it led to wrote."""
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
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


def refused(answer: dict, code: str = "encapsulated_net") -> str:
    """The message of an error answer with ``code``, which names no net by the library's ``#`` and id."""
    assert answer["error"]["code"] == code, answer
    message = answer["error"]["message"]
    assert "#" not in message, message
    return message


ENCAPSULATED = f"the net is encapsulated, so from outside it only its ports may be written. To make it land, {REMEDY}."


def shut_ledger(net: str) -> str:
    """Every reason a transition function's put at ``Ledger``, no port and not in its arc's
    reach, is refused for."""
    return (
        f"a put at place 'Ledger' of {net} is refused: {ENCAPSULATED.removesuffix('.')}; also, input arc 'post' of "
        f"transition 'Forge', which hands the transition function {net}, does not name place 'Ledger' in its reaches, and "
        f"a transition function changes only the places its arc reaches. Name it in the arc's reaches, "
        f"reaches=('Ledger',), beside any it names already."
    )


def inside(net: str) -> str:
    """Why a net inside the encapsulated net ``net``, as the wire names it, takes no inject."""
    return (
        f"the net is inside {net}, which is encapsulated, so from outside {net} nothing inside it is written. Put the "
        f"token at a port of {net} and let one of its transitions carry it in, or declare {net} exposed."
    )


IN_ITS_TREE = (
    "a transition function changes no net of the tree its own net is in, nor of the tree of a transition function whose "
    "call launched its firing, but a net a token its firing took carries, where what it writes lands with the firing. "
    "So a net changes only inside the program's own calls, the order of events does not depend on timing, and the "
    "drawing shows every way a transition reaches a net. Hand the result on through an output arc, or through a port of "
    "a net the firing takes."
)


CARRIED = (
    "a transition function reads only the nets of its tree that its firing carries, a net a token it took or read "
    "carries and the nets inside it: it is handed its tokens through its arcs, its parameters by name and its firing by "
    "`firing`. So the drawing shows every way a transition reaches a net, and what a transition function sees does not "
    "depend on timing. Hand the function what it needs through an arc that takes or reads a token, a parameter of its "
    "net, or its `firing`."
)


def asked_of_a_control(label: str) -> str:
    """Why a control's function, by its label, changes no net."""
    return (
        f"the function of control {label!r} asked for it, and a control's function reads the net and changes "
        f"nothing: it gives one command, which the net applies whole or refuses whole. Give the change as the "
        f"command the function returns."
    )


def asked(what: str) -> str:
    return (
        f"{what} asked for it, and a guard, a priority, a timing, a key function and a selector change no net. The "
        "library calls them to decide what fires and when, and what it decides must still hold when it acts. Make the "
        "change in a transition function, or from the program between firings."
    )


def asked_of_a_placement(transition: str) -> str:
    """Why a placement function, by its transition's name, changes no net."""
    return (
        f"the placement function of transition {transition!r} asked for it, and a placement function is handed what the "
        "transition function returned and nothing else: it reads no net and changes none. Read or change a net in the "
        "transition function, through what it is handed, and return what the routing needs."
    )


# The library's own name for a net no template built, which no text the runner writes may carry.
LIBRARY_ID = re.compile(r"#\d")


def texts(lines: list[dict]) -> list[tuple[str, str]]:
    """The texts the lines carry that may name a net, each with what carries it:
    an error answer, a ``failed`` (in ``nested`` or not), a failed firing in an
    answer, a log entry and an ``execution_stopped``."""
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
        elif "firings" in line.get("result", {}):
            found.extend(("answer", firing["error"]) for firing in line["result"]["firings"] if "error" in firing)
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
        assert refused["error"]["code"] == "encapsulated_net" and REMEDY in refused["error"]["message"]
        assert refused["error"]["message"].startswith("an inject at place 'Ledger'"), "the answer names the request"
        state = (await connection.send("get_state"))["result"]
        assert state["marking"]["places"]["Ledger"]["count"] == 0, "nothing was added"

    async def test_at_every_place_of_a_net_that_marks_no_port_and_none_of_one_declared_exposed(self):
        encapsulated = await loaded(portless_post, "portless-post")
        exposed = await loaded(exposed_portless_post, "exposed-portless-post")
        for place in ("Inbox", "Ledger"):
            refused = await encapsulated.send("inject", {"place": place, "token": "Letter"})
            assert refused["error"]["code"] == "encapsulated_net" and f"place {place!r}" in refused["error"]["message"]
            assert code(await exposed.send("inject", {"place": place, "token": "Letter"})) == "injected"
        places = (await encapsulated.send("get_state"))["result"]["marking"]["places"]
        assert places["Inbox"]["count"] == places["Ledger"]["count"] == 0, "nothing was added"

    async def test_by_a_port_pair_on_an_encapsulated_net_and_an_exposed_one(self):
        encapsulated = await loaded(branch, "branch")
        assert code(await encapsulated.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"})) == "encapsulated_net"
        exposed = await loaded(exposed_branch, "exposed-branch")
        assert code(await exposed.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"})) == "injected"

    async def test_by_path_inside_a_net_declared_exposed(self):
        """Each inner net by its own rule: an encapsulated post at its port, an exposed one
        anywhere."""
        connection = await loaded(exposed_branch, "exposed-branch")
        ids = (await connection.send("get_state"))["result"]["marking"]["places"]["Posts"]["tokens"]
        encapsulated, exposed = ([{"place": "Posts", "token": entry["id"], "net": ""}] for entry in ids)
        subnet = [{"place": "Branch"}]
        assert code(await connection.send("inject", {"place": "Inbox", "path": encapsulated, "token": "L"})) == "injected"
        assert code(await connection.send("inject", {"place": "Ledger", "path": encapsulated, "token": "L"})) == "encapsulated_net"
        assert code(await connection.send("inject", {"place": "Ledger", "path": exposed, "token": "L"})) == "injected"
        assert code(await connection.send("inject", {"place": "Ledger", "path": subnet, "token": "L"})) == "encapsulated_net"
        assert code(await connection.send("inject", {"place": "Inbox", "path": subnet, "token": "L"})) == "injected"

    async def test_by_path_inside_an_encapsulated_net_at_no_place(self):
        """An encapsulated net shields the nets inside it: an inject into
        any of them answers ``encapsulated_net``, at a port and at a place of an exposed
        post alike, and a refusal the inner net makes by its own rule says so."""
        connection = await loaded(branch, "branch")
        ids = (await connection.send("get_state"))["result"]["marking"]["places"]["Posts"]["tokens"]
        encapsulated, exposed = ([{"place": "Posts", "token": entry["id"], "net": ""}] for entry in ids)
        subnet = [{"place": "Branch"}]
        for place, path in (("Inbox", encapsulated), ("Ledger", exposed), ("Inbox", subnet)):
            refused = await connection.send("inject", {"place": place, "path": path, "token": "L"})
            assert code(refused) == "encapsulated_net" and "is inside net" in refused["error"]["message"], (place, path)
        for path in (encapsulated, subnet):
            refused = await connection.send("inject", {"place": "Ledger", "path": path, "token": "L"})
            assert code(refused) == "encapsulated_net" and REMEDY in refused["error"]["message"], "the post's own rule"
        for path in (encapsulated, exposed, subnet):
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
        assert message == f"an inject at place 'Ledger' of net 'portless-post' is refused: {ENCAPSULATED}"
        built = await loaded(lone_post, "lone-post")
        message = refused(await built.send("inject", {"place": "Ledger", "token": "L"}))
        assert message == f"an inject at place 'Ledger' of net 'lone-post' is refused: {ENCAPSULATED}", "not 'Runner Post'"
        encapsulated = await loaded(branch, "branch")
        message = refused(await encapsulated.send("inject", {"place": "Branch", "port": "Inbox", "token": "L"}))
        assert message == f"an inject at port 'Inbox' of subnet place 'Branch' of net 'branch' is refused: {ENCAPSULATED}"

    async def test_an_inner_net_by_its_template_and_nested_id_or_by_its_nested_id_alone(self):
        connection = await loaded(hall, "hall")
        built, bare = (token_path("Posts", token) for token in await token_ids(connection, "Posts"))
        for path, named in (
            (built, f"net 'Runner Post' (nested_id {await nested_id(connection, built)})"),
            (bare, f"the net with nested_id {await nested_id(connection, bare)}"),
        ):
            message = refused(await connection.send("inject", {"place": "Ledger", "path": path, "token": "L"}))
            assert message == f"an inject at place 'Ledger' of {named} is refused: {ENCAPSULATED}"
        office = token_path("Offices", (await token_ids(connection, "Offices"))[0])
        subnet = [*office, {"place": "Branch"}]
        message = refused(await connection.send("inject", {
            "place": "Ledger", "nested_id": await nested_id(connection, subnet), "token": "L",
        }))
        named = f"net 'Runner Post' (nested_id {await nested_id(connection, subnet)})"
        around = f"net 'Runner Office' (nested_id {await nested_id(connection, office)})"
        assert message == (
            f"an inject at place 'Ledger' of {named} is refused: {ENCAPSULATED.removesuffix('.')}; also, "
            f"{inside(around).replace('the net is', f'{named} is', 1)}"
        ), "a subnet, by nested_id, whose net around is encapsulated too"

    async def test_the_encapsulated_net_around_by_each_of_the_three(self):
        encapsulated = await loaded(branch, "branch")
        post, exposed = (token_path("Posts", token) for token in await token_ids(encapsulated, "Posts"))
        subnet = [{"place": "Branch"}]
        why = inside("net 'branch'")
        for path, named in (
            (post, f"net 'Runner Post' (nested_id {await nested_id(encapsulated, post)})"),
            (exposed, f"net 'Runner Exposed Post' (nested_id {await nested_id(encapsulated, exposed)})"),
            (subnet, f"net 'Runner Post' (nested_id {await nested_id(encapsulated, subnet)})"),
        ):
            message = refused(await encapsulated.send("inject", {"place": "Inbox", "path": path, "token": "L"}))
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
        """A control's function changes no net, asked as a guard is: a change it asks
        for answers ``internal``, naming the net as an inject would."""
        connection = await loaded(hall, "hall")
        bare = token_path("Posts", (await token_ids(connection, "Posts"))[1])
        message = refused(await connection.send("press", {"control": "forge"}), "internal")
        named = f"the net with nested_id {await nested_id(connection, bare)}"
        assert message == (
            f"control 'forge' raised ReadOnlyError: a put at place 'Ledger' on {named} is refused: "
            f"{asked_of_a_control('Forge')}"
        )
        encapsulated = await loaded(reloading_branch, "reloading-branch")
        post = token_path("Posts", (await token_ids(encapsulated, "Posts"))[0])
        message = refused(await encapsulated.send("press", {"control": "reload"}), "internal")
        named = f"net 'Runner Post' (nested_id {await nested_id(encapsulated, post)})"
        assert message == (
            f"control 'reload' raised ReadOnlyError: loading a marking on {named} is refused: "
            f"{asked_of_a_control('Reload')}"
        )

    @pytest.mark.reads_outside_its_token
    async def test_a_question_that_writes_a_net(self):
        """A selector met at a ``fire``, a key function at an ``inject``, as the
        token lands: refused with ``ReadOnlyError``, the selector's before any launch
        with ``net_function_failed``. A ``query``, a ``distinct`` and a ``set_filter``
        read the keys the tokens landed with, and ask no key function."""
        selector = await loaded(meddling_selector, "meddling-selector")
        [answer] = await selector.send_all("fire")  # the answer alone: nothing was launched
        assert refused(answer, "net_function_failed") == (
            "a firing met an error before any launch: ReadOnlyError: a put at place 'Ledger' on net "
            f"'meddling-selector' is refused: {asked('the transition selector')}"
        )
        keys = await loaded(meddling_keys, "meddling-keys")
        message = refused(await keys.send("inject", {"place": "Inbox", "token": "Parcel"}), "internal")
        why = asked("a key function of place 'Inbox'")
        assert message == f"ReadOnlyError: a put at place 'Ledger' on net 'meddling-keys' is refused: {why}"
        letters = {"function": "equal", "key": "text", "value": "Letter"}
        assert (await keys.send("query", {"filter": letters}))["result"]["count"] == 1
        assert (await keys.send("distinct", {"key": "text"}))["result"]["values"] == ["Letter"]
        assert "result" in await keys.send("set_filter", {"filter": letters})

    async def test_a_guard_that_writes_at_its_last_asking_before_the_launch(self):
        """The guard answers until its last asking, the one that settles the launch,
        and writes there: the request is refused before anything is taken, so
        nothing is told, neither ``launched`` nor ``failed``, nothing is launched, and
        the answer is ``net_function_failed``, naming the act and the net."""
        connection = await loaded(late_guard, "late-guard")
        why = asked("the guard of transition 'File'")
        wrote = f"ReadOnlyError: a put at place 'Ledger' on net 'late-guard' is refused: {why}"
        requests = (
            ("fire", {}, 1, "a firing"),
            ("fire", {"transition": "File"}, 1, "firing 'File' by name"),
            ("step", {}, 1, "a step"),
            ("press", {"control": "file"}, 1, "a press of 'file'"),
        )
        for request_id, (method, params, writes_at, act) in enumerate(requests, start=10):
            LATE.update(armed=True, asked=0, writes_at=writes_at)
            out = await connection.owner.handle({"id": str(request_id), "method": method, "params": params})
            LATE["armed"] = False
            assert LATE["asked"] == writes_at, f"{method} {params}"
            expected = f"{act} met an error before any launch: {wrote}"
            assert out.lines == [{"id": str(request_id), "error": {"code": "net_function_failed", "message": expected}}], (
                f"{method} {params}: the answer alone, no failed made up"
            )
            assert out.launches == [], f"{method} {params}: nothing launched"
        state = (await connection.send("get_state"))["result"]
        assert state["marking"]["places"]["Inbox"]["count"] == 1, "the letter never left"
        assert (await connection.send("get_log"))["result"]["entries"] == [], "nothing fired or failed"
        for method, params, writes_at, _act in requests:
            LATE.update(armed=True, asked=0, writes_at=writes_at + 1)  # one asking more is never reached
            answer = await connection.send(method, params)
            LATE["armed"] = False
            assert LATE["asked"] == writes_at, f"{method} {params}: the asking that wrote above was the last"
            assert [firing["transition"] for firing in answer["result"]["firings"]] == ["File"], f"{method} {params}"
            assert "result" in await connection.send("reset")


@pytest.mark.asyncio
class TestHowTheTextOfAFailureNamesANet:
    """A ``failed``, in ``nested`` or not, a failed firing in an answer, a log entry
    and an ``execution_stopped`` name a net as an error answer does, for a firing the runner launched, an inner
    one included; and a net that is not loaded (one a factory, a control or a
    question built) is named by its template, ``(not loaded)``, or as a net that is
    not loaded (PROTOCOL.md §3)."""

    async def test_a_transition_function_that_writes_a_net_it_holds(self):
        connection, said = await failing(forger, "forger", "fire", {"wait": True})
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = shut_ledger(f"the net with nested_id {await nested_id(connection, post)}")
        assert said == [
            ("failed", f"EncapsulatedNetError: {text}"), ("answer", f"EncapsulatedNetError: {text}"),
            ("log", f"EncapsulatedNetError: {text}"),
        ]
        connection, said = await failing(forger, "forger", "start")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = shut_ledger(f"the net with nested_id {await nested_id(connection, post)}")
        assert said == [
            ("failed", f"EncapsulatedNetError: {text}"), ("execution_stopped", text), ("log", f"EncapsulatedNetError: {text}"),
        ]

    async def test_a_net_the_failed_firing_took_and_lost_is_named_alike_everywhere(self):
        """The post leaves the marking with the failure, so the log entry and the
        ``execution_stopped`` are worded before the owner forgets it, as the
        ``failed`` is."""
        connection = await loaded(taker, "taker")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        named = f"the net with nested_id {await nested_id(connection, post)}"
        said = texts(await connection.send_all("start")) + texts([await connection.send("get_log")])
        text = shut_ledger(named)
        assert said == [
            ("failed", f"EncapsulatedNetError: {text}"), ("execution_stopped", text), ("log", f"EncapsulatedNetError: {text}"),
        ]

    async def test_a_transition_function_that_sets_a_parameter_of_a_net_it_holds(self):
        connection, said = await failing(tuner, "tuner", "start")
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = (
            f"setting parameter 'speed' on net 'Tuned Post' (nested_id {await nested_id(connection, post)}) is "
            "refused: a transition function of the net around it holds the net, and its parameters, switches, tie-break, stepping "
            "rules, selector and firing by name stay with the program and the runner. Make the change from the "
            "program or the runner, between firings, or give the net a transition of its own that makes it."
        )
        assert said == [
            ("failed", f"HeldByFiringError: {text}"), ("execution_stopped", text),
            ("log", f"HeldByFiringError: {text}"),
        ]

    async def test_a_placement_function_and_a_selector_that_write(self):
        _connection, said = await failing(placing_post, "placing-post", "start")
        why = asked_of_a_placement("File")
        text = f"a put at place 'Ledger' on net 'placing-post' is refused: {why}"
        assert said == [
            ("failed", f"ReadOnlyError: {text}"), ("execution_stopped", text), ("log", f"ReadOnlyError: {text}"),
        ]
        _connection, said = await failing(meddling_selector, "meddling-selector", "start")
        text = f"a put at place 'Ledger' on net 'meddling-selector' is refused: {asked('the transition selector')}"
        assert said == [("execution_stopped", text)]

    async def test_an_inner_firing_the_runner_launched(self):
        """The runner's ``fire`` launches the inner firing: the ``failed`` the engine
        lifts from the inner net carries the refusal to the runner, and the answer,
        written at the landing, carries it too. The transition function wrote a net
        of its own tree, which names the function's transition."""
        connection, said = await failing(scribbler, "scribbler", "fire", {"wait": True})
        other = token_path("Others", (await token_ids(connection, "Others"))[0])
        text = (
            "ReadOnlyError: a put at place 'Ledger' on the net with nested_id "
            f"{await nested_id(connection, other)} is refused: the transition function of transition 'Scribble' asked for it, and "
            f"{IN_ITS_TREE}"
        )
        assert said == [("nested failed", text), ("answer", text), ("log", text)]

    async def test_an_inner_firing_whose_transition_function_reads_a_net_of_its_tree(self):
        """A transition function's reading of a net of its tree is named as a change
        is: the net as the wire names it."""
        connection, said = await failing(peeker, "peeker", "fire", {"wait": True})
        other = token_path("Others", (await token_ids(connection, "Others"))[0])
        text = (
            "NotCarriedError: reading the marking of the net with nested_id "
            f"{await nested_id(connection, other)} is refused: the transition function of transition 'Peek' asked for it, and "
            f"{CARRIED}"
        )
        assert said == [("nested failed", text), ("answer", text), ("log", text)]

    async def test_a_transition_function_that_fires_a_net_it_took(self):
        """A transition function fires no net it took: its firing fails, and the
        ``failed`` names the net as an error answer does."""
        connection, said = await failing(driver, "driver", "fire", {"wait": True})
        post = token_path("Posts", (await token_ids(connection, "Posts"))[0])
        text = (
            f"a firing on the net with nested_id {await nested_id(connection, post)} is refused: a transition "
            "function of the net around it holds the net, and a net a token carries fires on its own turn, never "
            "inside a firing of the net around it, so that a failed firing leaves nothing behind in it. Let the net "
            "fire on its turn, and take what a transition function needs from one of its ports once it is at rest."
        )
        assert said == [
            ("failed", f"HeldByFiringError: {text}"), ("answer", f"HeldByFiringError: {text}"),
            ("log", f"HeldByFiringError: {text}"),
        ]

    async def test_a_factory_that_writes_a_net_it_built_at_a_load_and_a_reset(self):
        for factory, name, named in (
            (seeding, "seeding", "a net that is not loaded"),
            (seeding_a_template, "seeding-a-template", "net 'Runner Post' (not loaded)"),
        ):
            message = refused(await Wire(factory).send("load", {"net": name}), "load_failed")
            assert message == f"EncapsulatedNetError: a put at place 'Ledger' of {named} is refused: {ENCAPSULATED}", name
        message = refused(await Wire(seeding_inside).send("load", {"net": "seeding-inside"}), "load_failed")
        assert message == (
            "EncapsulatedNetError: a put at place 'Inbox' of a net that is not loaded is refused: the net is inside a net "
            "that is not loaded, which is encapsulated, so from outside that net nothing inside it is written. Put the token "
            "at a port of that net and let one of its transitions carry it in, or declare that net exposed."
        )
        connection = await loaded(reset_refused(), "reset-refused")
        message = refused(await connection.send("reset"), "load_failed")
        assert message == f"EncapsulatedNetError: a put at place 'Ledger' of a net that is not loaded is refused: {ENCAPSULATED}"

    async def test_a_module_refused_on_import(self, monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).parent / "runner_nets"))
        answer = await Wire(seeding).send("load", {"module": "runner_refused_import", "function": "post"})
        assert refused(answer, "load_failed") == (
            "importing runner_refused_import: EncapsulatedNetError: a put at place 'Ledger' of a net that is not loaded is "
            f"refused: {ENCAPSULATED}"
        )

    async def test_a_control_and_a_key_function_that_write_a_net_they_built(self):
        connection = await loaded(building, "building")
        message = refused(await connection.send("press", {"control": "build"}), "internal")
        assert message == (
            f"control 'build' raised ReadOnlyError: a put at place 'Ledger' on a net that is not loaded is refused: "
            f"{asked_of_a_control('Build')}"
        )
        message = refused(await connection.send("inject", {"place": "Inbox", "token": "Parcel"}), "internal")
        why = asked("a key function of place 'Inbox'")
        assert message == f"ReadOnlyError: a put at place 'Ledger' on net 'Runner Post' (not loaded) is refused: {why}"

    async def test_no_text_names_a_net_by_the_librarys_id(self, monkeypatch):
        """Every case above, and every refusal an error answer gives, once more:
        what the runner writes carries no ``#`` and digits."""
        monkeypatch.syspath_prepend(str(Path(__file__).parent / "runner_nets"))
        said = []
        for factory, name, method, params in (
            (forger, "forger", "fire", {"wait": True}), (forger, "forger", "start", None),
            (tuner, "tuner", "start", None),
            (taker, "taker", "start", None),
            (placing_post, "placing-post", "start", None), (meddling_selector, "meddling-selector", "start", None),
            (meddling_selector, "meddling-selector", "fire", None), (driver, "driver", "fire", {"wait": True}),
            (driver, "driver", "start", None), (scribbler, "scribbler", "fire", None),
            (scribbler, "scribbler", "start", None),
            (building, "building", "press", {"control": "build"}),
            (building, "building", "inject", {"place": "Inbox", "token": "Parcel"}),
            (meddling_keys, "meddling-keys", "inject", {"place": "Inbox", "token": "Parcel"}),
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
        encapsulated = await loaded(branch, "branch")
        for path in [[{"place": "Branch"}]] + [token_path("Posts", token) for token in await token_ids(encapsulated, "Posts")]:
            said.extend(texts(await encapsulated.send_all("inject", {"place": "Inbox", "path": path, "token": "L"})))
        kinds = {kind for kind, _text in said}
        assert kinds == {"error", "failed", "nested failed", "answer", "log", "execution_stopped"}, kinds
        assert [text for _kind, text in said if LIBRARY_ID.search(text)] == []


class TestExposedOnTheWire:

    @pytest.mark.asyncio
    async def test_a_net_declared_exposed_shows_it_and_any_other_net_does_not(self):
        connection = await loaded(branch, "branch")
        state = (await connection.send("get_state"))["result"]
        assert "exposed" not in state["topology"]
        ids = state["marking"]["places"]["Posts"]["tokens"]
        encapsulated, exposed = [
            (await connection.send("get_state", {"path": [{"place": "Posts", "token": entry["id"], "net": ""}]}))["result"]
            for entry in ids
        ]
        assert "exposed" not in encapsulated["topology"] and exposed["topology"]["exposed"] is True
        top = (await (await loaded(exposed_branch, "exposed-branch")).send("get_state"))["result"]["topology"]
        assert top["exposed"] is True

    def test_the_wire_topology_reads_exposed(self):
        bare = {"places": [], "transitions": [], "arcs": [], "tie_break": "first_declared"}
        topology = wire.Topology.model_validate({**bare, "exposed": True})
        assert topology.exposed is True and wire.Topology.model_validate(bare).exposed is None
