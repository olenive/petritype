"""The shared conformance net ``post-office`` (PROTOCOL.md §11, §5.1, §12.7): a
post is a net of its own that marks one place as a port and is encapsulated, as every
net not declared exposed is, and a second post is the same net declared exposed, so that a
transcript shows an encapsulated net and an exposed one, an outer transition function that
writes at a port and lands, one that writes to a place that is not a port and fails, and
an ``inject`` refused with ``encapsulated_net`` where the same ``inject`` into the exposed
post lands.

Its names, places, transitions, templates and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/19_encapsulated_nets.json``,
``33_a_refused_write_tells_every_reason.json`` and ``36_a_place_of_two_classes.json``. A post is a net built from the template
``Post`` or ``Exposed Post``: ``Inbox``, a port, and ``Ledger``, its own place, both
of strings and empty, ``Shelf``, a port, empty, and no transitions; ``Exposed Post`` declares itself
exposed. ``Shelf`` holds tokens of two classes, ``Parcel`` and ``Packet``, each with the one
field ``weight``, so that only the class's name in a token's JSON says which it is.
The net's ``Deliver`` takes a letter and the front post, through an arc that
names ``Inbox`` in its ``reaches``, as a transition function writing a port of an
encapsulated net it took must, puts the letter into the post's ``Inbox`` and passes the
post on back into ``Posts``, where it keeps its id and its position. Its ``Forge`` takes a
forgery and the front post, through an arc that names ``Ledger`` in its ``reaches``, as
a transition function changing any place of a net it took must, and puts the forgery into
the post's ``Ledger``, which the front post, being encapsulated, refuses, since it is no
port, so the firing fails and both tokens are back where they were. Had it landed, the
transition function would pass the post on back into ``Posts``. Its ``Audit`` waits for
its launch (``waits_for_launch``): a firing chosen for it is reserved and takes the front
post, which is then held, so nothing is put into it; launched, it passes the post on back
into ``Posts``, where it keeps its id and its position.

The post office itself is declared exposed. An encapsulated net shields
the nets inside it, the nets its tokens carry included, from the program and the
runner: an ``inject`` into a post, by path or by nested id, lands only when every
net around the post is declared exposed. Exposed, the post office leaves each post to
its own rule, so the transcript's three injects keep their meaning: the encapsulated
post takes a note at its ``Inbox`` and refuses one at its ``Ledger``
(``encapsulated_net``), both addressed by path, and the exposed post takes one at its
``Ledger``, addressed by its nested id, so that the shared
transcripts hold an ``inject`` by nested id that lands. The transition functions are not
affected: ``Deliver`` and ``Forge`` are judged by the posts' own rule and the arcs'
``reaches``.

The templates are registered, so a post has a saved form and ``Posts`` is
serializable through them, as the ``trays`` net registers its own.
"""

from pydantic import BaseModel

from petritype import PassOn, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
)
from petritype.core.serialisation import Templates


class Parcel(BaseModel):
    """A parcel, by its weight in grams."""

    weight: int


class Packet(BaseModel):
    """A packet, by its weight in grams: the same field as a parcel's."""

    weight: int


def _post(exposed: bool) -> Net:
    return NetOperations.build([
        Place("Inbox", str, port=True),
        Place("Ledger", str),
        Place("Shelf", Parcel | Packet, port=True),
    ], exposed=exposed)


@Templates.template("Post")
def post_template() -> Net:
    """The ``Post`` template: the port ``Inbox`` and the place ``Ledger``, of
    strings, and the port ``Shelf``, of parcels and packets, holding no tokens, and no transitions. No parameters. It does not
    declare itself exposed, so it is encapsulated."""
    return _post(exposed=False)


@Templates.template("Exposed Post")
def exposed_post_template() -> Net:
    """The ``Exposed Post`` template: a ``Post`` that declares itself exposed."""
    return _post(exposed=True)


def deliver(letter: str, post: Net) -> PassOn[Net]:
    """The letter taken is moved into the post's ``Inbox``, a port, and the post is
    passed on."""
    NestedNets.put(post, "Inbox", [PassOn(letter)])
    return PassOn(post)


def audit(post: Net) -> PassOn[Net]:
    """The post, audited, is passed on back into ``Posts``."""
    return PassOn(post)


def forge(forgery: str, post: Net) -> PassOn[Net]:
    """The forgery goes into the post's ``Ledger``, which is not a port: an encapsulated
    post refuses it. Had it landed, the post would be passed on back into ``Posts``."""
    NestedNets.put(post, "Ledger", [forgery])
    return PassOn(post)


@petri_net(
    name="post-office",
    description="Letters are delivered to a post's inbox, and a forgery written into its ledger is refused",
)
def post_office() -> Net:
    return NetOperations.build([
        Place("Letters", str, ["Dear Ada"]),
        Place("Forgeries", str, ["IOU"]),
        Place("Posts", Net, [post_template(), exposed_post_template()], nested=True),
        Transition(
            "Deliver", deliver,
            inputs=[
                Arcs.take("letter", "Letters"),
                Arcs.take("post", "Posts", reaches=(Arcs.reach("Inbox", passes_on="letter"),)),
            ],
            outputs=[Arcs.output("post", "Posts", passes_on="post")],
        ),
        Transition(
            "Forge", forge,
            inputs=[Arcs.take("forgery", "Forgeries"), Arcs.take("post", "Posts", reaches=("Ledger",))],
            outputs=[Arcs.output("post", "Posts", passes_on="post")],
        ),
        Transition(
            "Audit", audit, inputs=[Arcs.take("post", "Posts")],
            outputs=[Arcs.output("post", "Posts", passes_on="post")],
            waits_for_launch=True,
        ),
    ], exposed=True)
