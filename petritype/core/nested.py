"""Nets inside nets: the one import for programs whose tokens or places hold Petri nets.

A token of a place declared ``Place(..., nested=True)`` holds inner nets:
it is a ``Net`` itself (one unnamed inner net) or implements
``__petritype_nets__(self) -> dict[str, Net]``. A
``SubnetPlace(name, net)`` holds one net, its subnet, for the outer net's
whole life, reached from outside only through the places the subnet marks
``Place(..., port=True)``, which an arc names by ``Port(name, port)``.
The outer net runs them as part of running itself, in the order the place's
``Stepping`` rule gives (``stepping="inner_first"``, the default,
``"take_turns"``, ``"outer_first"`` or ``"passive"``), gathers their events into
its own log as ``Nested`` records with the path to the net they happened in, a
tuple of ``PathStep`` values, tells a firing inside as an ``InnerFiring``, and
lets its transition functions reach inside the tokens they hold with
``NestedNets.put`` and ``take``, at the places their arcs name in ``reaches``.
``NetParams`` are the net-level parameters an inner net exposes to the program
and the runner (``build(..., params={...})``, read as ``net.params``). The
program reads a subnet with ``net.subnet(name)`` and steps or changes it inside
``NestedNets.subnet_scope``.

Every net is encapsulated unless it declares itself exposed (``build(...,
exposed=True)``): from outside it, tokens are put, taken and replaced only at its
ports (``EncapsulatedNetError`` otherwise), a transition function writes only the places its arc
names in ``reaches`` (``UndeclaredReachError`` otherwise), and a transition function of the net around
it may not set its knobs, fire it by name or load a marking into it (``HeldByFiringError``).
``EncapsulatedNets`` says who is outside and what stays allowed.

Everything here lives in ``petritype.core.net_components`` and
``petritype.core.events`` (the engine needs it); this module is the short
spelling.
"""

from petritype.core.events import InnerFiring, Nested, PathStep, Port
from petritype.core.net_components import (
    NESTED_NETS_METHOD, EncapsulatedNetError, EncapsulatedNets, HeldByFiringError, NestedNets, NetParams, Stepping,
    SubnetHeldError, SubnetPlace, UndeclaredReachError,
)

__all__ = [
    "NESTED_NETS_METHOD", "EncapsulatedNetError", "EncapsulatedNets", "HeldByFiringError", "InnerFiring", "Nested", "NestedNets",
    "NetParams", "PathStep", "Port", "Stepping", "SubnetHeldError", "SubnetPlace", "UndeclaredReachError",
]
