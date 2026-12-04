"""Conversion of durations to float seconds, shared by the time helpers.

The clocks and the sleep functions want a float. A duration given as an int
can be too large for one, and a nan compares false with every deadline. Both
are settled here, in one place, for ``python_utils.time`` and
``python_utils.generators``.
"""

import math
import typing

from python_utils import _aliases, _special

#: Positive infinity, the duration that never ends.
INFINITY: float = float('inf')


def saturating_float(value: typing.Any) -> float:
    """Convert a number to a float, with infinity for one beyond its range.

    A finite number that is too large for a float, such as the int
    ``10**400`` or ``Fraction(10**400)``, becomes infinity with the sign of
    the number instead of raising ``OverflowError``. A value whose type has
    an ``__index__`` and no ``__float__`` is converted through its index,
    as ``float()`` does, and the sign is that of the index, because such a
    value need not compare with zero.

    Args:
        value: Anything that ``float()`` takes.

    Raises:
        TypeError: If ``float()`` does not take the value.

    >>> saturating_float(2)
    2.0
    >>> saturating_float(10**400)
    inf
    >>> saturating_float(-(10**400))
    -inf
    """
    # An int or a float of a subclass counts by the value it stores, as it
    # does in the sums of 4.2.2, not by what its own `__float__` says. A
    # plain int or float is no `Fraction`, so it skips that lookup, which
    # a timeout generator would pay for each sleep (TIME-R13-PERF-01).
    plain: bool = type(value) is int or type(value) is float
    number: typing.Any = value if plain else _special.snapshot(value)
    # A `Fraction` is divided out from the parts it stores, as its own
    # `__float__` does, without reading them through its class again
    # (TIME-R20-07).
    parts: tuple[typing.Any, typing.Any] | None = (
        None if plain else _special.fraction_parts(number)
    )
    try:
        return float(number) if parts is None else parts[0] / parts[1]
    except OverflowError:
        positive: bool = number > 0 if parts is None else parts[0] > 0
        return INFINITY if positive else -INFINITY


def to_seconds(seconds: _aliases.Number, name: str) -> float:
    """Convert a number of seconds to a float, rejecting nan.

    An int beyond the float range becomes infinity with the sign of the
    int, so it behaves as ``float('inf')`` does in the same place.

    Args:
        seconds: The duration in seconds.
        name: The name of the parameter, for the error message.

    Returns:
        The duration as a float, which may be infinite.

    Raises:
        ValueError: If the duration is nan, which compares false with every
            deadline and so would never end a wait.

    >>> to_seconds(2, 'interval')
    2.0
    >>> to_seconds(10**400, 'interval')
    inf
    >>> to_seconds(-(10**400), 'interval')
    -inf
    >>> to_seconds(float('nan'), 'interval')
    Traceback (most recent call last):
        ...
    ValueError: interval must not be nan
    """
    float_seconds: float = (
        seconds if type(seconds) is float else saturating_float(seconds)
    )
    # A plain float now, which `math.isnan` reads as `!=` would.
    if math.isnan(float_seconds):
        raise ValueError(f'{name} must not be nan')
    return float_seconds
