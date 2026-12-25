"""Which numbers a number with a fraction, a ``float``, can hold."""

import math


class FiniteNumbers:
    """Functions that judge a number given where a number with a fraction belongs."""

    @staticmethod
    def fits(number: float) -> bool:
        """Whether ``number``, whole or with a fraction, is finite as a ``float``: a NaN, an
        infinity and a whole number too large for one (1 and 400 zeros), for which
        ``math.isfinite`` raises, are not."""
        try:
            return math.isfinite(number)
        except OverflowError:
            return False
