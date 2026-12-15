"""Hypothesis profiles for property-based and stateful tests.

Default ``ci`` profile is fast and deterministic (``max_examples=50``,
``derandomize=True``). Set ``HYPOTHESIS_PROFILE=deep`` (or run
``just test-properties-deep``) for deeper randomized exploration.
"""

import os

from hypothesis import settings

settings.register_profile(
    "ci",
    max_examples=50,
    derandomize=True,
    deadline=None,
)
settings.register_profile(
    "deep",
    max_examples=1000,
    derandomize=False,
    deadline=None,
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
