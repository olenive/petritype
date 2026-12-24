"""A saved form written by hand in a test, complete as a load asks (``rules/from-outside.md`` 13)."""

from typing import Any, Optional

from petritype import Net
from petritype.core.serialisation import JsonForm


def saved_form(net: Net, marking: Any, *, params: Optional[dict] = None, switched_on: Optional[dict] = None, **parts: Any) -> dict:
    """The form of ``net`` with ``marking``: every parameter and switch as it has them, those
    of ``params`` and ``switched_on`` in their stead, its template if it has one, and ``parts``."""
    return {
        **({} if net.template is None else {"template": net.template}),
        "marking": marking,
        "params": {**{name: JsonForm.param(value) for name, value in net.params.items()}, **(params or {})},
        "switched_on": {**{each.name: each.name not in net.switched_off for each in net.transitions}, **(switched_on or {})},
        **parts,
    }
