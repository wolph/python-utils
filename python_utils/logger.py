"""
This module provides a base class `LoggerBase` and a derived class `Logged`
for adding logging capabilities to classes. The `LoggerBase` class expects
a `logger` attribute to be a `logging.Logger` or compatible instance and
provides methods for logging at various levels. The `Logged` class
automatically adds a named logger to the class, which is created the first
time the class or one of its instances uses it.

Classes:
    LoggerBase:
        A base class that adds logging utilities to a class.
    Logged:
        A derived class that automatically adds a named logger to a class.

Example:
    >>> class MyClass(Logged):
    ...     def __init__(self):
    ...         Logged.__init__(self)

    >>> my_class = MyClass()
    >>> my_class.debug('debug')
    >>> my_class.info('info')
    >>> my_class.warning('warning')
    >>> my_class.error('error')
    >>> my_class.exception('exception')
    >>> my_class.log(0, 'log')
"""

from __future__ import annotations

import abc
import collections.abc
import functools
import logging
import sys
import types
import typing

if typing.TYPE_CHECKING:
    import typing_extensions

from . import decorators

__all__ = ['Logged']

#: Accepted values for the logging ``exc_info`` parameter: a bool, an
#: ``(type, value, traceback)`` triple, a bare exception instance, or ``None``.
# From the logging typeshed, converted to be compatible with Python 3.8
# https://github.com/python/typeshed/blob/main/stdlib/logging/__init__.pyi
_ExcInfoType: typing.TypeAlias = (
    bool
    | tuple[
        type[BaseException],
        BaseException,
        types.TracebackType | None,
    ]
    | tuple[None, None, None]
    | BaseException
    | None
)
#: Extra frames between ``Logger.exception`` and its caller. Up to Python 3.10
#: ``Logger.exception`` calls ``Logger.error``, and ``logging`` counts that
#: frame against the ``stacklevel``. From Python 3.11 it skips its own frames.
_EXCEPTION_FRAMES: int = int(sys.version_info < (3, 11))
#: Parameter specification capturing a wrapped logger method's arguments.
_P = typing.ParamSpec('_P')
#: Covariant return-type variable for wrapped logger methods.
_T = typing.TypeVar('_T', covariant=True)


class LoggerProtocol(typing.Protocol):
    """Structural type for any ``logging.Logger``-compatible logger.

    Objects that provide these methods (such as a ``logging.Logger`` or a
    ``loguru`` logger) can be used as the ``logger`` attribute of a
    ``LoggerBase`` subclass. Only the shape matters; no inheritance required.
    """

    def debug(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``DEBUG`` level."""

    def info(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``INFO`` level."""

    def warning(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``WARNING`` level."""

    def error(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``ERROR`` level."""

    def critical(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``CRITICAL`` level."""

    def exception(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``ERROR`` level, including exception information."""

    def log(
        self,
        level: int,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at the integer ``level``."""


def _is_python_function(function: object) -> bool:
    """Return whether ``function`` is written in Python.

    A function with a code object of its own runs in a frame, which shows
    in the traceback of an error that it raises. The slot wrappers of the
    built-in types have none, and on PyPy they are functions too, so the
    type of the function alone does not tell them apart.

    Args:
        function: The function, method or slot wrapper to look at.

    Returns:
        ``True`` for a function that is defined in Python.
    """
    return isinstance(getattr(function, '__code__', None), types.CodeType)


def _is_python_allocator(new: collections.abc.Callable[..., object]) -> bool:
    """Return whether calling ``new`` first runs a function written in Python.

    That is a ``__new__`` defined in Python, also behind one or more
    ``functools.partial`` objects. Python checks the arguments of such a
    function at the call, before its body runs. A native allocator such as
    ``int.__new__`` checks them in native code, together with their
    values.

    Args:
        new: The ``__new__`` that is called.

    Returns:
        ``True`` when the first code that the call runs is Python code.
    """
    function: object = new
    while isinstance(function, functools.partial):
        function = typing.cast(object, function.func)

    return _is_python_function(function)


def _arguments_can_be_for_init(
    new: collections.abc.Callable[..., object],
    cls: type,
    error: TypeError,
) -> bool:
    """Return whether arguments that ``new`` rejected can be for ``__init__``.

    They can when the class has an ``__init__`` that is written in Python,
    ``new`` is a ``__new__`` written in Python, and the ``TypeError``
    itself shows that ``new`` did not take them. Python raises it at the
    call when the arguments do not fit the parameters, before the function
    runs, so the traceback ends at the caller. An error from the body of
    the ``__new__``, or from Python code that it calls, has a frame below
    the caller, and then ``__new__`` took the arguments. A native
    allocator such as ``int.__new__``, ``float.__new__``, ``str.__new__``
    or ``tuple.__new__`` rejects an argument that is too many and a value
    that it cannot convert in the same way, without a frame, so its error
    is never taken for arguments of ``__init__``. ``object.__new__`` does
    not get here: it never gets the arguments. What ``inspect.signature``
    reports is not used: a ``__signature__`` or a wrapped function can
    advertise other parameters than the function has.

    Args:
        new: The ``__new__`` that raised ``error`` for the arguments.
        cls: The class that is being instantiated.
        error: The ``TypeError`` as it was caught in the frame that called
            ``new``.

    Returns:
        ``True`` when ``new`` may be called again without the arguments.
    """
    if not _is_python_function(type.__getattribute__(cls, '__init__')):
        return False

    if not _is_python_allocator(new):
        return False

    # The first entry is the frame that caught the error, which is the
    # frame that called `new`.
    traceback: types.TracebackType | None = error.__traceback__
    return traceback is not None and traceback.tb_next is None


def _create_instance(
    new: collections.abc.Callable[..., _T],
    cls: type[_T],
    args: tuple[typing.Any, ...],
    kwargs: dict[str, typing.Any],
) -> _T:
    """Create an instance with the next ``__new__`` in line.

    The constructor arguments are passed on, so that a class which is created
    in ``__new__`` gets its value, as ``int`` and ``str`` do. A ``__new__``
    that does not take them is called without, the way it always was, but
    only when the arguments can belong to an ``__init__``: the class has an
    ``__init__`` that is written in Python, the ``__new__`` is written in
    Python, and it raised its ``TypeError`` at the call, before any of its
    code ran, so the second call repeats nothing. In every other case the
    ``TypeError`` is the answer, so ``int`` keeps rejecting a list instead
    of returning ``0``, also under a class with an ``__init__`` of its own.

    Args:
        new: The next ``__new__`` in the method resolution order.
        cls: The class to create an instance of.
        args: The positional constructor arguments.
        kwargs: The keyword constructor arguments.

    Returns:
        The new instance.

    Raises:
        TypeError: When ``new`` rejects the arguments and they cannot be for
            ``__init__``, or when it accepts them in neither form. The error
            is the one for the call with the arguments.
    """
    if new is object.__new__:
        # `object.__new__` takes no arguments, they are for `__init__`.
        return new(cls)

    try:
        return new(cls, *args, **kwargs)
    except TypeError as error:
        if not _arguments_can_be_for_init(new, cls, error):
            raise

        try:
            return new(cls)
        except TypeError:
            raise error from None


#: Name of the class attribute that caches the default logger of a class.
_LOGGER_CACHE: str = '_python_utils_logger'


class _ClassLogger:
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
        cached: typing.Any = namespace.get(_LOGGER_CACHE)
        if cached is None:
            cached = owner._create_logger()
            setattr(owner, _LOGGER_CACHE, cached)

        return cached


class LoggerBase(abc.ABC):
    """Class which automatically adds logging utilities to your class when
    inheriting. Expects `logger` to be a logging.Logger or compatible instance.

    Adds easy access to debug, info, warning, error, exception and log methods

    >>> class MyClass(LoggerBase):
    ...     logger = logging.getLogger(__name__)
    ...
    ...     def __init__(self):
    ...         Logged.__init__(self)

    >>> my_class = MyClass()
    >>> my_class.debug('debug')
    >>> my_class.info('info')
    >>> my_class.warning('warning')
    >>> my_class.error('error')
    >>> my_class.exception('exception')
    >>> my_class.log(0, 'log')
    """

    # I've tried using a protocol to properly type the logger but it gave all
    # sorts of issues with mypy so we're using the lazy solution for now. The
    # actual classes define the correct type anyway
    logger: typing.Any
    # logger: LoggerProtocol

    @classmethod
    def __get_name(  # pyright: ignore[reportUnusedFunction]
        cls, *name_parts: object
    ) -> str:
        """Join the non-empty, stripped ``name_parts`` into a dotted name.

        Every part goes through ``str()`` first, so a ``__module__`` that is
        ``None`` gives the part ``'None'``.
        """
        parts: list[str] = [str(part).strip() for part in name_parts]
        return '.'.join(part for part in parts if part)

    @classmethod
    def _log_kwargs(
        cls,
        exc_info: _ExcInfoType,
        stack_info: bool,
        stacklevel: int,
        extra: collections.abc.Mapping[str, object] | None,
    ) -> dict[str, typing.Any]:
        """Build the keyword arguments that every log method forwards.

        Subclasses with a logger that does not take the ``logging`` keyword
        arguments can override this method.

        Args:
            exc_info: Exception information to attach to the record.
            stack_info: Whether to attach the current stack to the record.
            stacklevel: How many frames up the caller of the log method is.
            extra: Extra attributes for the record.

        Returns:
            The keyword arguments for the method of ``cls.logger``.
        """
        return {
            'exc_info': exc_info,
            'stack_info': stack_info,
            # One level more, so the record names the caller of the log
            # method instead of the log method itself.
            'stacklevel': stacklevel + 1,
            'extra': extra,
        }

    @decorators.wraps_classmethod(logging.Logger.debug)
    @classmethod
    def debug(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``DEBUG`` level on the class logger."""
        return cls.logger.debug(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )

    @decorators.wraps_classmethod(logging.Logger.info)
    @classmethod
    def info(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``INFO`` level on the class logger."""
        return cls.logger.info(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )

    @decorators.wraps_classmethod(logging.Logger.warning)
    @classmethod
    def warning(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``WARNING`` level on the class logger."""
        return cls.logger.warning(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )

    @decorators.wraps_classmethod(logging.Logger.error)
    @classmethod
    def error(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``ERROR`` level on the class logger."""
        return cls.logger.error(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )

    @decorators.wraps_classmethod(logging.Logger.critical)
    @classmethod
    def critical(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``CRITICAL`` level on the class logger."""
        return cls.logger.critical(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )

    @decorators.wraps_classmethod(logging.Logger.exception)
    @classmethod
    def exception(
        cls,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = True,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at ``ERROR`` level with exception info attached."""
        return cls.logger.exception(  # type: ignore[no-any-return]
            msg,
            *args,
            **cls._log_kwargs(
                exc_info,
                stack_info,
                stacklevel + _EXCEPTION_FRAMES,
                extra,
            ),
        )

    @decorators.wraps_classmethod(logging.Logger.log)
    @classmethod
    def log(
        cls,
        level: int,
        msg: object,
        *args: object,
        exc_info: _ExcInfoType = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: collections.abc.Mapping[str, object] | None = None,
    ) -> None:
        """Log ``msg`` at the integer ``level`` on the class logger."""
        return cls.logger.log(  # type: ignore[no-any-return]
            level,
            msg,
            *args,
            **cls._log_kwargs(exc_info, stack_info, stacklevel, extra),
        )


class Logged(LoggerBase):
    """Class which automatically adds a named logger to your class when
    inheriting.

    Adds easy access to debug, info, warning, error, exception and log methods

    >>> class MyClass(Logged):
    ...     def __init__(self):
    ...         Logged.__init__(self)

    >>> my_class = MyClass()
    >>> my_class.debug('debug')
    >>> my_class.info('info')
    >>> my_class.warning('warning')
    >>> my_class.error('error')
    >>> my_class.exception('exception')
    >>> my_class.log(0, 'log')

    >>> my_class._Logged__get_name('spam')
    'spam'

    The logger is named after the module and the class. It is created on the
    first use of ``logger``, through the class or an instance, and every
    subclass gets the logger of its own name. That name is the identity of
    the logger, as logging configuration refers to it, so two classes with
    the same module and name share one logger with its level and handlers,
    also when one is a subclass of the other. A ``logger`` that is assigned
    in a class body or on a class is used instead, by that class and its
    subclasses.

    >>> class Child(MyClass):
    ...     pass

    >>> Child.logger.name.rpartition('.')[2]
    'Child'
    >>> MyClass.logger.name.rpartition('.')[2]
    'MyClass'
    """

    if typing.TYPE_CHECKING:
        logger: logging.Logger
    else:
        logger = _ClassLogger()

    @classmethod
    def __get_name(cls, *name_parts: object) -> str:
        """Build the dotted logger name via ``LoggerBase``'s joiner."""
        return typing.cast(
            str,
            LoggerBase._LoggerBase__get_name(*name_parts),  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType, reportAttributeAccessIssue]
        )

    @classmethod
    def _create_logger(cls) -> logging.Logger:
        """Create the default logger, named after the module and the class.

        ``logging.getLogger`` returns one logger per name, so classes with
        the same module and name get the same logger. It returns the root
        logger for an empty name and for the name of the root logger
        itself. A class never gets that one:
        such a name becomes ``python_utils.logged.<qualname>``, with
        ``unnamed`` for a class without a usable qualified name.

        Returns:
            The logger for this class.
        """
        name: str = cls.__get_name(cls.__module__, cls.__name__)
        if not name or name == logging.root.name:
            qualname: str = cls.__get_name(cls.__qualname__) or 'unnamed'
            name = f'python_utils.logged.{qualname}'

        return logging.getLogger(name)

    def __new__(
        cls, *args: typing.Any, **kwargs: typing.Any
    ) -> typing_extensions.Self:
        """
        Create a new instance of the class.

        The logger of the class exists after the first instance at the
        latest. It is named using the module and class name.

        Args:
            *args: Variable length argument list.
            **kwargs: Arbitrary keyword arguments.

        Returns:
            An instance of the class.
        """
        _: logging.Logger = cls.logger
        return _create_instance(super().__new__, cls, args, kwargs)
