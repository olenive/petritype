"""Refused on import by the rule on closed nets: it seeds a private place of a
closed net that no template builds, from outside the net."""

from petritype.core.executable_graph_components import ExecutableGraphOperations, ListPlaceNode, NestedNets

POST = ExecutableGraphOperations.construct_graph([ListPlaceNode("Inbox", str, port=True), ListPlaceNode("Ledger", str)])
NestedNets.put(POST, "Ledger", ["Seed"])


def post():
    return POST
