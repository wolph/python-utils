"""The text of a caller's value inside an error message of this package."""

import collections.abc


def shown(
    value: object,
    convert: collections.abc.Callable[[object], str] = str,
) -> str:
    """Return the text of ``value`` for an error message, whatever it is.

    CPython refuses to write an int of more than
    ``sys.get_int_max_str_digits()`` digits as a decimal and raises
    ``ValueError``, also for such an int inside a list. A ``__repr__`` of
    its own can raise anything. Inside an error message that would replace
    the error that is being reported, so an int that cannot be written is
    described by its size, and any other value by its type.

    Args:
        value: The value that the message is about.
        convert: How the value is written, ``str`` or ``repr``.

    Returns:
        The text of the value, or a description of it in angle brackets.

    >>> shown(5), shown('5', repr)
    ('5', "'5'")
    """
    try:
        return convert(value)
    except Exception:
        if isinstance(value, int):
            # The method of `int` itself, never one that a subclass
            # overrides, reads the stored number (PR4-R8-05).
            return f'<int of {int.bit_length(value)} bits>'

        return f'<{type(value).__name__} that cannot be shown>'
