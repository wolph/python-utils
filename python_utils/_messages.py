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

    >>> shown(5), shown('5', repr)
    ('5', "'5'")
    """
    try:
        return convert(value)
    except ValueError:
        if isinstance(value, int):
            return f'<int of {value.bit_length()} bits>'

        return f'<{type(value).__name__} with too many digits to show>'
    except Exception:
        return f'<{type(value).__name__} that cannot be shown>'
