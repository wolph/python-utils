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
from ._class_logger import DefaultLogger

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
#: What the ``_python_utils_translate`` of a backend takes: the class, the
#: name of the log method, the level of ``log`` as its only item (empty
#: otherwise), the message, its positional arguments, ``exc_info``,
#: ``extra``, the logger and the keywords from ``_log_kwargs``. It logs a
#: call that needs translation and returns ``None``, or returns the leading
#: arguments for a call of the logger that the log method makes itself, so
#: that the logger sees the frame of the log method as in 4.2.2.
_Translate: typing.TypeAlias = collections.abc.Callable[
    [
        typing.Any,
        str,
        tuple[object, ...],
        object,
        tuple[object, ...],
        typing.Any,
        typing.Any,
        typing.Any,
        dict[str, typing.Any],
    ],
    tuple[int | str, ...] | None,
]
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


#: The readers of the function of a bound method, of the code of a
#: function and of the traceback of an exception, the descriptors of those
#: types themselves, read once.
_METHOD_FUNC: collections.abc.Callable[[object], object] = (
    types.MethodType.__dict__['__func__'].__get__
)
_FUNCTION_CODE: collections.abc.Callable[[object], object] = (
    types.FunctionType.__dict__['__code__'].__get__
)
_TRACEBACK: collections.abc.Callable[
    [BaseException], types.TracebackType | None
] = BaseException.__dict__['__traceback__'].__get__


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
    # The types and their own descriptors decide, so neither a
    # `__class__` nor a `__code__` that an object reports counts
    # (PR4-R9-7). A bound method is judged by its function.
    if issubclass(type(function), types.MethodType):
        function = _METHOD_FUNC(function)

    if not issubclass(type(function), types.FunctionType):
        return False

    code: object = _FUNCTION_CODE(function)
    return issubclass(type(code), types.CodeType)


#: What ``_class_attribute`` and ``_stored_function`` give for a name that
#: is not defined, so that an attribute which holds ``None`` differs from it.
_ABSENT: object = object()

#: What ``_class_attribute`` gives when a namespace that it has to read holds
#: a key that is not an exact ``str``, whose ``__eq__`` the lookup would run.
_UNREADABLE: object = object()
#: The flag of ``type.__flags__`` for a class made at run time, and the
#: reader of those flags.
_HEAP_TYPE: int = 1 << 9
_TYPE_FLAGS: collections.abc.Callable[[type], int] = type.__dict__[
    '__flags__'
].__get__
#: The readers of the method resolution order and of the namespace of a
#: class, the descriptors of ``type`` itself, read once.
_TYPE_MRO: collections.abc.Callable[[type], tuple[type, ...]] = type.__dict__[
    '__mro__'
].__get__
_TYPE_DICT: collections.abc.Callable[
    [type], types.MappingProxyType[str, object]
] = type.__dict__['__dict__'].__get__


def _class_attribute(kind: type, name: str, default: object = None) -> object:
    """Return the attribute ``name`` as the namespace of a class holds it.

    It is looked up along the method resolution order of ``kind``, as
    Python looks up a special method, without binding it and without
    asking the metaclass. A namespace is only searched when its keys are
    all exact ``str``, as a key of a ``str`` subclass with the hash of
    ``name`` would have its ``__eq__`` run by the lookup
    (PR85-R21-PARTIALMETHOD-CALLABLE-LOOKUP). The keys are read by
    iteration, which compares nothing.

    Args:
        kind: The class.
        name: The name of the attribute, such as ``__call__``.
        default: What to return when no class defines it.

    Returns:
        The attribute, ``default`` when no class defines it, or
        ``_UNREADABLE`` when a namespace before the one that defines it
        holds a key that is not an exact ``str``.
    """
    order: tuple[type, ...] = _TYPE_MRO(kind)
    for owner in order:
        namespace: types.MappingProxyType[str, object] = _TYPE_DICT(owner)
        # A class that is not made at run time, as the builtin types,
        # holds the names that Python gave it, which are exact `str`.
        # The type of each key is tested by identity, which runs no code
        # of a metaclass of a key type (PR4-R9).
        if _TYPE_FLAGS(owner) & _HEAP_TYPE:
            for key in namespace:
                if type(key) is not str:
                    return _UNREADABLE
        if name in namespace:
            return namespace[name]

    return default


def _runs_python_first(function: object) -> bool:
    """Return whether calling ``function`` first runs a function in Python.

    That is a function defined in Python, also behind one or more
    ``functools.partial`` objects, a bound method of one, or an object
    whose class has a ``__call__`` that is one, as the ``__call__`` of a
    class written in Python is (PR4-R8-01). The type of each object
    decides, read through the descriptors of ``functools.partial``,
    ``staticmethod`` and ``classmethod``, not the ``__class__`` that it
    reports (PR4-R9-7). Python checks the arguments of
    such a function at the call, before its body runs. A native function
    such as ``int.__new__`` checks them in native code, together with their
    values.

    Args:
        function: The ``__new__`` or ``__init__`` that is called.

    Returns:
        ``True`` when the first code that the call runs is Python code.
        ``False`` as well for a chain of ``__call__`` objects that comes
        back to an object it passed, such as the ``__call__`` of a native
        method, which is a native method itself.
    """
    # A function of exactly the function type with a code object of its
    # own is the common case. On PyPy the builtin methods are functions
    # too, with a code of another type, and go through the loop below.
    if type(function) is types.FunctionType and (
        type(_FUNCTION_CODE(function)) is types.CodeType
    ):
        return True

    seen: set[int] = set()
    while id(function) not in seen:
        seen.add(id(function))
        if issubclass(type(function), functools.partial):
            function = functools.partial.__dict__['func'].__get__(function)
        elif _is_python_function(function):
            return True
        else:
            function = _class_attribute(type(function), '__call__')
            if function is _UNREADABLE:
                return False
            if issubclass(type(function), staticmethod):
                function = staticmethod.__dict__['__func__'].__get__(function)
            elif issubclass(type(function), classmethod):
                function = classmethod.__dict__['__func__'].__get__(function)

    return False


def _arguments_can_be_for_init(
    new: collections.abc.Callable[..., object],
    cls: type,
    error: TypeError,
) -> bool:
    """Return whether arguments that ``new`` rejected can be for ``__init__``.

    They can when the class has an ``__init__`` that is written in Python,
    ``new`` is a ``__new__`` written in Python, both as
    ``_runs_python_first`` decides, and the ``TypeError``
    itself shows that ``new`` did not take them. Python raises it at the
    call when the arguments do not fit the parameters, before the function
    runs, so the traceback ends at the caller. An error from the body of
    the ``__new__``, or from Python code that it calls, has a frame below
    the caller, and then ``__new__`` took the arguments. A native
    allocator such as ``int.__new__``, ``float.__new__``, ``str.__new__``
    or ``tuple.__new__`` rejects an argument that is too many and a value
    that it cannot convert in the same way, without a frame, so its error
    is never taken for arguments of ``__init__``. The ``__init__`` is read
    from the namespaces of the class, so a descriptor of the caller does not
    run for the decision (PR85-R15-INIT-ERROR-LOOKUP). ``object.__new__`` does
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
    # The first entry is the frame that caught the error, which is the
    # frame that called `new`. It is read through the descriptor of
    # `BaseException`, which a subclass of `TypeError` cannot override.
    # An error from the body ends the decision before the `__init__` or
    # `new` are looked at (PR85-R9-ALLOCATOR).
    traceback: types.TracebackType | None = _TRACEBACK(error)
    if traceback is None or traceback.tb_next is not None:
        return False

    # The allocator is judged first, and the `__init__` is read from the
    # namespaces without running a descriptor of the caller, whose error
    # would replace the error of `new` (PR85-R15-INIT-ERROR-LOOKUP).
    if not _runs_python_first(new):
        return False

    init: object = _raw_init(cls)
    return init is not None and _runs_python_first(init)


#: What ``_raw_init`` calls to look through a descriptor it knows.
_Unwrap = collections.abc.Callable[[typing.Any], object]


def _itself(found: object) -> object:
    """Return ``found``, the object that a call runs first.

    Args:
        found: A function or a ``functools.partial``.

    Returns:
        ``found``.
    """
    return found


#: The ``__get__`` of the descriptors that ``_raw_init`` looks through, the
#: type that the object which holds it has to be an instance of, and what
#: the call of that object runs first. The ``__get__`` is compared by
#: identity, so no ``__hash__`` or ``__eq__`` of a caller runs, and the
#: type is checked as well, as a class can take the ``__get__`` of another
#: type, whose descriptors refuse its objects (PR85-R20-INIT-BINDER-RECEIVER).
#: ``functools.partial`` has a ``__get__`` from Python 3.14 on. Before that
#: its entry holds ``_ABSENT``, which ``_raw_init`` never compares, as it
#: returns an object without a ``__get__`` first.
_KNOWN_BINDERS: tuple[tuple[object, type, _Unwrap], ...] = (
    (types.FunctionType.__dict__['__get__'], types.FunctionType, _itself),
    (
        staticmethod.__dict__['__get__'],
        staticmethod,
        staticmethod.__dict__['__func__'].__get__,
    ),
    (
        classmethod.__dict__['__get__'],
        classmethod,
        classmethod.__dict__['__func__'].__get__,
    ),
    (
        functools.partial.__dict__.get('__get__', _ABSENT),
        functools.partial,
        _itself,
    ),
)

#: The instance namespace of ``functools.partialmethod``, which is written
#: in Python and keeps the function that it wraps in the attribute ``func``.
_PARTIALMETHOD_DICT: typing.Any = functools.partialmethod.__dict__['__dict__']

#: The methods of ``dict`` itself, which a subclass of ``dict`` that an
#: instance namespace can be does not replace.
_dict_keys: collections.abc.Callable[
    [dict[object, object]], collections.abc.Iterable[object]
] = dict.__dict__['keys']
_dict_get: collections.abc.Callable[
    [dict[object, object], object, object], object
] = dict.__dict__['get']


def _stored_function(method: object) -> object:
    """Return the function that a ``functools.partialmethod`` wraps.

    It is read from the instance namespace, without the ``__eq__`` of a key
    that is not an exact ``str``, whose hash can equal the one of ``func``.

    Args:
        method: An object whose type is exactly ``functools.partialmethod``.

    Returns:
        The function, or ``_ABSENT`` when the namespace has no ``func`` or a
        key that is not an exact ``str``.
    """
    namespace: dict[object, object] = _PARTIALMETHOD_DICT.__get__(method)
    for key in _dict_keys(namespace):
        if type(key) is not str:
            return _ABSENT

    return _dict_get(namespace, 'func', _ABSENT)


def _partialmethod_wrapper(*args: object, **kwargs: object) -> None:
    """Stand for the ``_method`` that ``functools.partialmethod`` makes.

    The lookup of a ``partialmethod`` on its class gives a function of
    ``functools`` that is written in Python whenever the stored callable
    binds to itself or cannot be bound, which 4.2.2 judged. This function
    is what ``_raw_init`` returns for it, and it is never called.

    Args:
        *args: Not used.
        **kwargs: Not used.
    """


def _partialmethod_call(stored: object) -> object | None:
    """Return what the lookup of a ``partialmethod`` that stores it runs.

    ``functools.partialmethod.__get__`` binds the stored callable, and
    makes its ``_method`` wrapper, a function written in Python, when the
    callable has no ``__get__``, is a function, which binds to itself
    without an object, or is a ``functools.partial``. A ``staticmethod`` or
    a ``classmethod`` gives a ``partial`` of the function that it wraps
    (PR85-R20-INIT-PARTIALMETHOD).

    Args:
        stored: The callable that the ``partialmethod`` keeps in ``func``.

    Returns:
        ``_partialmethod_wrapper`` for the wrapper, the function of a
        ``staticmethod`` or ``classmethod``, or ``None`` for any other
        descriptor, whose ``__get__`` would have to run.
    """
    binder: object = _class_attribute(type(stored), '__get__', _ABSENT)
    if binder is _UNREADABLE:
        return None
    if binder is _ABSENT:
        return _partialmethod_wrapper

    # The entries that give the object itself are the ones of a function
    # and of a `functools.partial`, whose `__get__` without an object gives
    # the object back, so the wrapper is made for them as well.
    for known, owner, unwrap in _KNOWN_BINDERS:
        if binder is known and issubclass(type(stored), owner):
            return (
                _partialmethod_wrapper if unwrap is _itself else unwrap(stored)
            )

    return None


def _known_callable(found: object) -> object | None:
    """Return what the call of ``found`` runs first, if its type tells.

    Args:
        found: The ``__init__`` or the function that a
            ``functools.partialmethod`` wraps.

    Returns:
        ``found`` itself when it has no ``__get__``, the function that a
        function, ``staticmethod``, ``classmethod`` or ``functools.partial``
        holds, or ``None`` for any other descriptor, a ``__get__`` that is
        ``None`` included, whose ``__get__`` would have to run to find out.
    """
    # A function of exactly the function type binds with its own
    # `__get__` and runs itself, which is the common case.
    if type(found) is types.FunctionType:
        return found

    binder: object = _class_attribute(type(found), '__get__', _ABSENT)
    if binder is _UNREADABLE:
        return None
    if binder is _ABSENT:
        return found

    for known, owner, unwrap in _KNOWN_BINDERS:
        if binder is known and issubclass(type(found), owner):
            return unwrap(found)

    return None


def _raw_init(cls: type) -> object | None:
    """Return the ``__init__`` of ``cls`` as its namespace holds it.

    Nothing of the caller runs: the attribute is read from the namespaces
    along the method resolution order, and only a function, a
    ``staticmethod``, a ``classmethod`` and a ``functools.partial`` are
    looked through, by the descriptors of their own types. An object
    without a ``__get__`` is called as it is, so it is returned as well.
    An object of exactly ``functools.partialmethod`` is judged by what its
    lookup runs, as 4.2.2 judged it, worked out from the callable that it
    stores (PR85-R20-INIT-PARTIALMETHOD).

    Args:
        cls: The class that is being instantiated.

    Returns:
        What the call of ``__init__`` runs first, or ``None`` for a
        descriptor of another type, whose ``__get__`` would have to run to
        find out, and for a namespace that ``_class_attribute`` does not
        read.
    """
    found: object = _class_attribute(cls, '__init__')
    if found is _UNREADABLE:
        return None
    kind: type = type(found)
    if kind is not functools.partialmethod:
        return _known_callable(found)

    stored: object = _stored_function(found)
    return None if stored is _ABSENT else _partialmethod_call(stored)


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
    Python, where an object whose class has a ``__call__`` written in
    Python counts as both, and it raised its ``TypeError`` at the call,
    before any of its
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

    #: The translation of a backend whose logger does not take the calls of
    #: `logging` as they are, such as ``Logurud``. ``None`` calls the logger
    #: as it is, as in 4.2.2 (PR85-R14-LOGGER-COOPERATIVE).
    _python_utils_translate: typing.ClassVar[_Translate | None] = None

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

    if typing.TYPE_CHECKING:
        # Type checkers see the classmethod of 5.0.0, so an override as a
        # classmethod (such as `Logurud._log_kwargs`) still type checks.
        @classmethod
        def _log_kwargs(
            cls,
            exc_info: _ExcInfoType,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]: ...

    else:

        @staticmethod
        def _log_kwargs(
            exc_info: _ExcInfoType,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]:
            """Build the keyword arguments that every log method forwards.

            Subclasses with a logger that does not take the ``logging`` keyword
            arguments can override this method, as a classmethod or a
            staticmethod. It is a staticmethod here, so the log methods can
            tell whether a class overrides it from one lookup, without the
            bound method that a classmethod makes, and skip the call when it
            does not: the class is not needed to build these keywords.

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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls, 'debug', (), msg, args, exc_info, extra, target, keywords
            )
            if lead is not None:
                target.debug(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.debug
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            msg, *args, **build(exc_info, stack_info, stacklevel, extra)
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls, 'info', (), msg, args, exc_info, extra, target, keywords
            )
            if lead is not None:
                target.info(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.info
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            msg, *args, **build(exc_info, stack_info, stacklevel, extra)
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls,
                'warning',
                (),
                msg,
                args,
                exc_info,
                extra,
                target,
                keywords,
            )
            if lead is not None:
                target.warning(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.warning
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            msg, *args, **build(exc_info, stack_info, stacklevel, extra)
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls, 'error', (), msg, args, exc_info, extra, target, keywords
            )
            if lead is not None:
                target.error(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.error
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            msg, *args, **build(exc_info, stack_info, stacklevel, extra)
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls,
                'critical',
                (),
                msg,
                args,
                exc_info,
                extra,
                target,
                keywords,
            )
            if lead is not None:
                target.critical(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.critical
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            msg, *args, **build(exc_info, stack_info, stacklevel, extra)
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel + _EXCEPTION_FRAMES, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls,
                'exception',
                (),
                msg,
                args,
                exc_info,
                extra,
                target,
                keywords,
            )
            if lead is not None:
                target.exception(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.exception
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + _EXCEPTION_FRAMES + 1,
                extra=extra,
            )

        return method(
            msg,
            *args,
            **build(
                exc_info, stack_info, stacklevel + _EXCEPTION_FRAMES, extra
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
        translate: _Translate | None = cls._python_utils_translate
        if translate is not None:
            target: typing.Any = cls.logger
            keywords: dict[str, typing.Any] = cls._log_kwargs(
                exc_info, stack_info, stacklevel, extra
            )
            lead: tuple[int | str, ...] | None = translate(
                cls,
                'log',
                (level,),
                msg,
                args,
                exc_info,
                extra,
                target,
                keywords,
            )
            if lead is not None:
                target.log(*lead, msg, *args, **keywords)
            return None

        method: collections.abc.Callable[..., None] = cls.logger.log
        build: typing.Any = cls._log_kwargs
        if build is _LOG_KWARGS:
            # The keywords of `_log_kwargs` itself, without its call.
            return method(
                level,
                msg,
                *args,
                exc_info=exc_info,
                stack_info=stack_info,
                stacklevel=stacklevel + 1,
                extra=extra,
            )

        return method(
            level, msg, *args, **build(exc_info, stack_info, stacklevel, extra)
        )


#: The function of ``LoggerBase._log_kwargs``. A log method whose class
#: finds exactly that function passes its keywords itself, which saves the
#: call and the dictionary.
_LOG_KWARGS: typing.Any = vars(LoggerBase)['_log_kwargs'].__func__


class Logged(LoggerBase, DefaultLogger):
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
    subclasses, also when that class is a mixin listed after ``Logged``.
    Deleting it again, also from ``Logged`` itself, brings the default
    loggers back.

    >>> class Child(MyClass):
    ...     pass

    >>> Child.logger.name.rpartition('.')[2]
    'Child'
    >>> MyClass.logger.name.rpartition('.')[2]
    'MyClass'
    """

    if typing.TYPE_CHECKING:
        logger: logging.Logger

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
