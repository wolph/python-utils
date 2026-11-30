"""The default ``logger`` of ``Logged`` and ``Logurud``, created on first use.

This module is private. ``python_utils.logger`` and ``python_utils.loguru``
put ``DefaultLogger`` after ``LoggerBase`` among the bases of their classes,
so the default lookup lives on a class of its own: a ``logger`` that is
assigned to ``Logged`` or ``Logurud`` itself, or to any subclass, is found
first, and deleting it uncovers the default again.
"""

from __future__ import annotations

import collections.abc
import typing

__all__ = ['ClassLogger', 'DefaultLogger']

#: Name of the class attribute that caches the default logger of a class.
LOGGER_CACHE: str = '_python_utils_logger'


class ClassLogger:
    """Descriptor that creates the default logger of a class on first use.

    It is a non-data descriptor, so a ``logger`` that is assigned in a class
    body or on a class is found first, for that class and its subclasses.
    Without one, every class asks its ``_create_logger`` classmethod for its
    logger. The answer is cached on the class itself, under a private name
    that is read from the namespace of the class, so a subclass never reads
    the cache of its parent.

    Nothing is created when a class is defined. A logger that exists at
    import time is disabled by a later ``logging.config.dictConfig``.
    """

    def __get__(self, instance: object, owner: type[typing.Any]) -> typing.Any:
        """Return the logger of ``owner``, creating it on the first call."""
        namespace: collections.abc.Mapping[str, typing.Any] = vars(owner)
        cached: typing.Any = namespace.get(LOGGER_CACHE)
        if cached is None:
            cached = owner._create_logger()
            setattr(owner, LOGGER_CACHE, cached)

        return cached


class DefaultLogger:
    """The class that holds the default ``logger`` lookup.

    A class that has it among its bases, after ``LoggerBase``, gets the
    logger of its ``_create_logger`` classmethod unless a class before it
    in the method resolution order has a ``logger`` of its own.
    """

    if typing.TYPE_CHECKING:
        logger: typing.Any
    else:
        logger = ClassLogger()
