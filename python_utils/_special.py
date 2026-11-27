"""Helpers for special values in arguments, shared by the checks for them.

An error message shows the value that was refused. The modules that check
their arguments build that part of the message here, so that a value which
cannot be shown never replaces the error it belongs to.
"""


def describe(value: object) -> str:
    """Return the ``repr`` of a value for an error message.

    An int with more digits than ``sys.get_int_max_str_digits()`` allows
    cannot be converted to text: its ``repr`` raises ``ValueError``, also
    inside a container such as a ``Fraction``. Such a value is described by
    its type, so the error that reports it is the one that is raised.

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
    except ValueError:
        return f'<{type(value).__name__} without a printable value>'
