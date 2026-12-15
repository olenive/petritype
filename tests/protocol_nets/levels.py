"""The shared conformance net ``levels`` (PROTOCOL.md §11, §12.7): the net of
``examples/subnet_places/levels.py``, deterministic as it stands, carried alone by
``python -m petritype.runner --module tests.protocol_nets.levels``."""

from examples.subnet_places.levels import levels  # noqa: F401  (the @petri_net factory)
