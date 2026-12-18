"""Business rules. Pure functions: no I/O and no clock, so they are trivial to unit-test."""

from __future__ import annotations

from typing import Final

NOTABLE_THRESHOLD: Final = 100.0  # TODO: name your thresholds instead of using magic numbers


def is_notable(value: float | None) -> bool:
    return value is not None and value >= NOTABLE_THRESHOLD
