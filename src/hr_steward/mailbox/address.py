"""One plain email address, and the domain that EFFECT-02 checks."""

import re

ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def is_single_address(text: str) -> bool:
    """True for one plain address with no name, list, comment or non-ASCII character."""
    return ADDRESS.fullmatch(text) is not None


def domain_of(text: str) -> str | None:
    """The lower-case domain of one plain address, or None when it is not one."""
    match = ADDRESS.fullmatch(text)
    return match.group(1).lower() if match else None
