"""Text of caller-supplied values for the error messages of this package."""

import collections.abc


def shown(
    value: object,
    convert: collections.abc.Callable[[object], str] = str,
) -> str:
    """Return the text of a value for an error message, whatever its size.

    CPython refuses to write an int of more than
    ``sys.get_int_max_str_digits()`` digits and raises ``ValueError``, also
    for an int inside a ``fractions.Fraction`` or a container. Inside an
    error message that would replace the error that is being reported, so
    such a value is described by its type, and an int by its size as well.
    A value that fails to convert for any other reason, such as a list
    nested too deeply for ``repr`` with its ``RecursionError``, is described
    by its type alone (review CVF-R7-02).

    An int, of any subclass, is written with the methods of ``int`` itself,
    which read the stored number, so a ``__repr__`` or ``bit_length`` of a
    subclass plays no part (review CVF-R8-03).

    >>> shown(5), shown('5', repr)
    ('5', "'5'")
    """
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return int.__repr__(value)
        except ValueError:
            return f'<int of {int.bit_length(value)} bits>'

    try:
        return convert(value)
    except ValueError:
        return f'<{type(value).__name__} with too many digits to show>'
    except Exception:
        return f'<{type(value).__name__} that cannot be shown>'
