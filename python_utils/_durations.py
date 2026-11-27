"""Conversion of durations to float seconds, shared by the time helpers.

The clocks and the sleep functions want a float. A duration given as an int
can be too large for one, and a nan compares false with every deadline. Both
are settled here, in one place, for ``python_utils.time`` and
``python_utils.generators``.
"""

from python_utils import _aliases

#: Positive infinity, the duration that never ends.
INFINITY: float = float('inf')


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
    float_seconds: float
    try:
        float_seconds = float(seconds)
    except OverflowError:
        float_seconds = INFINITY if seconds > 0 else -INFINITY
    if float_seconds != float_seconds:
        raise ValueError(f'{name} must not be nan')
    return float_seconds
