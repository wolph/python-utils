"""Values whose text raises, for the tests of error messages.

An error message that writes such a value with ``repr``, or writes its class
with ``repr`` of a metaclass, raises ``LoudError`` instead of the error it
was built for.
"""

import re
import typing


class LoudError(Exception):
    """Raised when a value or its class is written."""


class LoudMeta(type):
    """A metaclass that refuses to write its classes."""

    def __repr__(cls) -> str:
        """Raise instead of writing the class."""
        raise LoudError('repr of the class')


class Loud(metaclass=LoudMeta):
    """A value that refuses to be written, of a class that refuses too."""

    def __repr__(self) -> str:
        """Raise instead of writing the value."""
        raise LoudError('repr of the value')

    def __str__(self) -> str:
        """Raise instead of writing the value."""
        raise LoudError('str of the value')


#: The text of ``Loud`` itself in an error message.
LOUD_CLASS: str = "<class '_python_utils_tests.loud.Loud'>"

#: The text of a ``Loud`` value in an error message.
LOUD_VALUE: str = '<Loud object>'


def value() -> typing.Any:
    """Return a ``Loud`` value, typed to pass where any argument goes."""
    return Loud()


def exactly(message: str) -> str:
    """Return a pattern for exactly ``message``, with the loud texts in it.

    ``{cls}`` stands for the text of the class and ``{value}`` for that of
    the value.
    """
    text: str = message.format(cls=LOUD_CLASS, value=LOUD_VALUE)
    return f'^{re.escape(text)}$'
