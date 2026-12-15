"""Refused on import by the rule on encapsulated nets: it seeds a private place of a
encapsulated net that no template builds, from outside the net."""

from petritype.core.net_components import NetOperations, Place, NestedNets

POST = NetOperations.build([Place("Inbox", str, port=True), Place("Ledger", str)])
NestedNets.put(POST, "Ledger", ["Seed"])


def post():
    return POST
