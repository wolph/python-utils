"""Conversion of durations to float seconds, shared by the time helpers.

The clocks and the sleep functions want a float. A duration given as an int
can be too large for one, and a nan compares false with every deadline. Both
are settled here, in one place, for ``python_utils.time`` and
``python_utils.generators``.
"""

import operator
import typing

from python_utils import _aliases, _special

#: Positive infinity, the duration that never ends.
INFINITY: float = float('inf')


def _only_indexes(value: object) -> bool:
    """Tell whether ``float()`` converts the value through ``__index__``."""
    value_type: type[object] = type(value)
    return not hasattr(value_type, '__float__') and hasattr(
        value_type, '__index__'
    )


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
    # does in the sums of 4.2.2, not by what its own `__float__` says.
    number: typing.Any = _special.stored_number(value)
    if _only_indexes(number):
        number = _special.stored_number(operator.index(number))
    try:
        return float(number)
    except OverflowError:
        return INFINITY if number > 0 else -INFINITY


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
    float_seconds: float = saturating_float(seconds)
    if float_seconds != float_seconds:
        raise ValueError(f'{name} must not be nan')
    return float_seconds
