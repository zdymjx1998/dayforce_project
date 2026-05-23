"""Department enum and selection (LLD §4)."""

from __future__ import annotations

import random
from enum import Enum


class Department(str, Enum):
    """The three departments the guardrail can pin the session to."""

    SALES = "Sales"
    MARKETING = "Marketing"
    ENGINEERING = "Engineering"

    def __str__(self) -> str:  # so logging/prompts print "Sales", not "Department.SALES"
        return self.value


def select_department(forced: str | None = None, rng: random.Random | None = None) -> Department:
    """Return the session department.

    If ``forced`` is given it must name a valid department (case-sensitive on the
    enum value); an invalid value raises ``ValueError``. Otherwise a department is
    chosen at random. ``rng`` lets tests seed selection deterministically.
    """
    if forced is not None:
        try:
            return Department(forced)
        except ValueError as exc:
            valid = ", ".join(d.value for d in Department)
            raise ValueError(
                f"Invalid forced department {forced!r}; expected one of: {valid}"
            ) from exc

    chooser = rng if rng is not None else random
    return chooser.choice(list(Department))
