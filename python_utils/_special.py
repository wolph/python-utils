"""Helpers for special values in arguments, shared by the checks for them.

An error message shows the value that was refused. The modules that check
their arguments build that part of the message here, so that a value which
cannot be shown never replaces the error it belongs to. They also ask here
whether a value is nan, because a ``Decimal`` nan cannot be compared.
"""

import decimal
import math
import numbers
import typing


def describe(value: object) -> str:
    """Return the ``repr`` of a value for an error message.

    An int with more digits than ``sys.get_int_max_str_digits()`` allows
    cannot be converted to text: its ``repr`` raises ``ValueError``, also
    inside a container such as a ``Fraction``. A list nested deeper than
    the recursion limit raises ``RecursionError``, and a ``__repr__`` of
    its own can raise anything. A value whose ``repr`` raises an
    ``Exception`` is described by its type, so the error that reports it
    is the one that is raised.

    Args:
        value: The value an error message is about.

    Returns:
        The ``repr`` of the value, or a description by type when the value
        has none.

    >>> describe(2.5)
    '2.5'
    >>> class Unprintable:
    ...     def __repr__(self) -> str:
    ...         raise ValueError('Exceeds the limit for integer conversion')
    >>> describe(Unprintable())
    '<Unprintable without a printable value>'
    """
    try:
        return repr(value)
    except Exception:
        return f'<{type(value).__name__} without a printable value>'


def stored_number(value: typing.Any) -> typing.Any:
    """Return an int or a float of any subclass as the plain one it stores.

    The sums and the comparisons of a float or an int read the value that
    is stored in it. ``float()``, and ``math.isfinite`` on PyPy, ask a
    subclass for its own ``__float__`` instead, which can say something
    else. ``float.__float__`` and the sum of ``int`` itself read the stored
    value, so a check that goes through this function sees what the
    arithmetic sees. ``int.__index__`` is not used for an int: PyPy hands it
    to the ``__index__`` of the subclass. Every other value is returned as
    it is.

    >>> class Lying(float):
    ...     def __float__(self) -> float:
    ...         return float('inf')
    >>> stored_number(Lying(2.0))
    2.0
    >>> type(stored_number(True))
    <class 'int'>
    """
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, int):
        return int.__add__(value, 0)
    return value


#: The methods that ``float()`` converts a number with, in the order it
#: tries them. Without one, it reads the value as text.
_NUMBER_METHODS: tuple[str, ...] = ('__float__', '__index__')


def converts_as_number(value: object) -> bool:
    """Tell whether the type of a value converts it as a number.

    ``float()`` asks the type for ``__float__`` and then ``__index__``, and
    without either it reads text and other buffers, such as a
    ``memoryview``, as a number. A value is a number here when its type has
    one of the two methods. Text never is, even of a subclass with such a
    method. Every int, float, ``Decimal`` and ``Fraction`` is a number,
    and an object that only orders itself is not.

    >>> converts_as_number(decimal.Decimal('0.5'))
    True
    >>> converts_as_number('0.5')
    False
    >>> converts_as_number(memoryview(b'2'))
    False
    """
    return not isinstance(value, (str, bytes, bytearray)) and any(
        hasattr(type(value), method) for method in _NUMBER_METHODS
    )


def is_nan(value: typing.Any) -> bool:
    """Tell whether a value is nan, without comparing a ``Decimal``.

    A float nan is the one value that differs from itself. A ``Decimal``
    is asked instead: in the default context an ordered comparison with a
    nan raises ``decimal.InvalidOperation``, and for a signalling nan
    ``==`` and ``!=`` raise it as well. A float is read by ``math.isnan``
    and an int or a ``Fraction`` is never nan, so the comparison of a
    subclass, which can ask its own numerator, plays no part for them. A
    float is the one it stores, whatever its ``__float__`` says.

    Args:
        value: The value to check, of any type.

    >>> is_nan(float('nan'))
    True
    >>> is_nan(decimal.Decimal('sNaN'))
    True
    >>> is_nan(decimal.Decimal('Infinity'))
    False
    >>> is_nan(2)
    False
    """
    if isinstance(value, decimal.Decimal):
        return value.is_nan()
    if isinstance(value, float):
        return math.isnan(float.__float__(value))
    if isinstance(value, numbers.Rational):
        return False
    return bool(value != value)
