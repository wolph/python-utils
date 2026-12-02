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
#: Name of the class attribute that caches the namespaces of the classes
#: after the holder of the lookup, with the method resolution order that
#: they were taken from. The namespaces are live views, so a ``logger``
#: that is assigned to such a class later is still seen.
LATER_CACHE: str = '_python_utils_logger_later'

#: What ``LATER_CACHE`` holds: a method resolution order and the namespaces
#: of the classes after the holder of the lookup in it.
_Later = tuple[
    tuple[type, ...], tuple[collections.abc.Mapping[str, object], ...]
]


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
        """Return the logger of ``owner``, creating it on the first call.

        The classes after the holder of this descriptor are found once per
        method resolution order of ``owner`` and kept on ``owner``, because
        every log call asks for the logger, and walking the whole order
        each time made a disabled ``Logged.info`` twice as slow as in
        4.2.2.
        """
        namespace: collections.abc.Mapping[str, typing.Any] = vars(owner)
        order: tuple[type, ...] = owner.__mro__
        later: _Later | None = namespace.get(LATER_CACHE)
        if later is None or later[0] is not order:
            later = (order, self._later_namespaces(order))
            setattr(owner, LATER_CACHE, later)

        for space in later[1]:
            if 'logger' in space:
                value: object = space['logger']
                binder: typing.Any = getattr(type(value), '__get__', None)
                return (
                    value if binder is None else binder(value, instance, owner)
                )

        cached: typing.Any = namespace.get(LOGGER_CACHE)
        if cached is None:
            cached = owner._create_logger()
            setattr(owner, LOGGER_CACHE, cached)

        return cached

    def _later_namespaces(
        self, order: tuple[type, ...]
    ) -> tuple[collections.abc.Mapping[str, object], ...]:
        """Return the namespaces after the holder of this descriptor.

        A ``logger`` in one of them is not hidden by this descriptor, as it
        was not in 4.2.2. The namespace of ``object`` is left out, since
        nothing can be assigned to it.

        Args:
            order: The method resolution order of the class that is asked.

        Returns:
            The namespaces of the classes after the first one whose
            ``logger`` is this descriptor, in order.
        """
        spaces: list[collections.abc.Mapping[str, object]] = []
        later: bool = False
        for klass in order:
            space: collections.abc.Mapping[str, object] = vars(klass)
            if later:
                if klass is not object:
                    spaces.append(space)
            else:
                later = space.get('logger') is self

        return tuple(spaces)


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
