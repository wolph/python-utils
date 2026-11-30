"""The default ``logger`` of ``Logged`` and ``Logurud``, created on first use.

This module is private. ``python_utils.logger`` and ``python_utils.loguru``
put ``DefaultLogger`` after ``LoggerBase`` among the bases of their classes,
so the default lookup lives on a class of its own: a ``logger`` that is
assigned to ``Logged`` or ``Logurud`` itself, or to any subclass, is found
first, and deleting it uncovers the default again. The lookup gives way to
a ``logger`` of a class after it as well, such as a mixin.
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

    A ``logger`` of a class that comes after the holder of the descriptor
    in the method resolution order, such as a mixin listed after
    ``Logged``, would be hidden by it. The descriptor looks those classes
    up first and returns their ``logger``, bound as an attribute lookup
    binds it, so such a mixin's logger is used as it was in 4.2.2.

    Nothing is created when a class is defined. A logger that exists at
    import time is disabled by a later ``logging.config.dictConfig``.
    """

    def __get__(self, instance: object, owner: type[typing.Any]) -> typing.Any:
        """Return the logger of ``owner``, creating it on the first call."""
        found: tuple[object] | None = self._assigned(owner)
        if found is not None:
            (value,) = found
            binder: typing.Any = getattr(type(value), '__get__', None)
            return value if binder is None else binder(value, instance, owner)

        namespace: collections.abc.Mapping[str, typing.Any] = vars(owner)
        cached: typing.Any = namespace.get(LOGGER_CACHE)
        if cached is None:
            cached = owner._create_logger()
            setattr(owner, LOGGER_CACHE, cached)

        return cached

    def _assigned(self, owner: type[typing.Any]) -> tuple[object] | None:
        """Find a ``logger`` after the holder of this descriptor.

        Args:
            owner: The class whose ``logger`` is looked up.

        Returns:
            The ``logger`` in the namespace of the first class after the
            one that holds this descriptor in the method resolution order
            of ``owner``, as the only item of a tuple, or ``None`` when no
            later class has one.
        """
        later: bool = False
        for klass in owner.__mro__:
            namespace: collections.abc.Mapping[str, typing.Any] = vars(klass)
            if 'logger' not in namespace:
                continue

            value: object = namespace['logger']
            if later:
                return (value,)

            later = value is self

        return None


class DefaultLogger:
    """The class that holds the default ``logger`` lookup.

    A class that has it among its bases, after ``LoggerBase``, gets the
    logger of its ``_create_logger`` classmethod unless another class in
    its method resolution order, before or after this one, has a
    ``logger`` of its own.
    """

    if typing.TYPE_CHECKING:
        logger: typing.Any
    else:
        logger = ClassLogger()
