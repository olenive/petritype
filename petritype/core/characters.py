"""Text that can be saved and sent, and values as a sentence writes them. A Python string may hold half a character, a
surrogate alone (``"\\ud800"``), which cannot be written as UTF-8."""

import json
from typing import Any, Optional


class Characters:
    """Functions that find half a character in text, and judge a name."""

    @staticmethod
    def holds_half_a_character(text: str) -> bool:
        if text.isascii():  # noted in the string, so asked at no cost for its length
            return False
        try:
            text.encode()
        except UnicodeEncodeError:
            return True
        return False

    @staticmethod
    def half_in_json(value: Any, at: str = "") -> Optional[str]:
        """The path to the first text of ``value``, plain JSON, that holds half a
        character, a key of an object included, ``at`` being the path to ``value``;
        ``None`` where there is none."""
        if isinstance(value, str):
            return at if Characters.holds_half_a_character(value) else None
        if isinstance(value, dict):
            half = next((key for key in value if Characters.holds_half_a_character(key)), None)
            if half is not None:
                return f"{at}[{half!r}]"
            members: Any = value.items()
        elif isinstance(value, list):
            members = enumerate(value)
        else:
            return None
        for name, member in members:
            found = Characters.half_in_json(member, f"{at}[{name!r}]")
            if found is not None:
                return found
        return None

    @staticmethod
    def unfit_name(name: Any, what: str) -> Optional[str]:
        """Why ``name`` cannot name ``what``, or ``None``: it is empty, or holds half a
        character. A name may hold any whole character, and at least one."""
        if name == "":
            return f"{what} is named by the empty string; a name holds at least one character"
        if isinstance(name, str) and Characters.holds_half_a_character(name):
            return f"{what} is named {name!r}, which holds half a character"
        return None


class JsonWords:
    """A value of the net, of a request or of a saved form as a sentence for people writes it."""

    @staticmethod
    def of(value: Any) -> str:
        """``value`` as the wire writes it, in JSON's words: ``true``, ``null``, ``"red"``;
        as Python writes it where it has no JSON form."""
        try:
            words = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            return repr(value)
        return json.dumps(value) if Characters.holds_half_a_character(words) else words
