"""
This module provides a `Logurud` class that integrates the `loguru` logger
with the base logging functionality defined in `logger_module.LoggerBase`.

Classes:
    Logurud: A class that extends `LoggerBase` and uses `loguru` for logging.

Usage example:
    >>> from python_utils.loguru import Logurud
    >>> class MyClass(Logurud):
    ...     def __init__(self):
    ...         Logurud.__init__(self)
    >>> my_class = MyClass()
    >>> my_class.logger.info('This is an info message')
"""

from __future__ import annotations

import collections.abc
import logging
import sys
import types
import typing

import loguru

from . import (
    decorators,
    logger as logger_module,
)
from ._class_logger import DefaultLogger, backend
from ._shown import shown, type_name

__all__ = ['Logurud']

#: Accepted values for the ``exc_info`` parameter, as `logging` defines them:
#: a bool, an ``(type, value, traceback)`` triple, an exception or ``None``.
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
#: The standard `logging` level numbers and the `loguru` level of that name.
_LEVEL_NAMES: dict[int, str] = {
    10: 'DEBUG',
    20: 'INFO',
    30: 'WARNING',
    40: 'ERROR',
    50: 'CRITICAL',
}
#: The frames that ``exception`` adds to the ``stacklevel`` it hands to
#: ``_log_kwargs``, as ``LoggerBase.exception`` does for `logging`: up to
#: Python 3.10 ``Logger.exception`` counts its call of ``Logger.error``.
_EXCEPTION_FRAMES: int = int(sys.version_info < (3, 11))
#: Frames between the `loguru` call in ``Logurud._emit`` and the caller of a
#: log method: ``_emit`` itself and the log method.
_DEPTH: int = 2
#: The `loguru` method that ``Logurud._emit`` calls: the severity method of
#: the same name, or the generic ``log`` for ``Logurud.log``.
_Method: typing.TypeAlias = typing.Literal[
    'debug', 'info', 'warning', 'error', 'critical', 'log'
]


def _render(
    text: str,
    args: tuple[object, ...],
    keywords: collections.abc.Mapping[str, object],
) -> str:
    """Format ``args`` into ``text`` under the rules of ``Logurud``.

    Args:
        text: The message, as a string.
        args: The positional arguments of the log call, at least one.
        keywords: The keyword arguments from ``_log_kwargs``, which
            `loguru` would format a string message with as well.

    Returns:
        ``text.format(*args, **keywords)`` when the text has a ``{`` in
        it, and otherwise ``text % args``, where a single non-empty
        mapping is the operand itself as in `logging`.

    Raises:
        TypeError: When ``args`` do not fit a ``%`` message.
    """
    if '{' in text:
        return text.format(*args, **keywords)

    # The rule of `logging.LogRecord` for a single mapping argument.
    operand: object = args
    if (
        len(args) == 1
        and isinstance(args[0], collections.abc.Mapping)
        and args[0]
    ):
        (operand,) = args

    return text % operand


def _bind_parameters(bind: object) -> frozenset[str]:
    """Return the names that a keyword argument of ``bind`` would bind.

    ``bind`` takes the values to bind as ``**kwargs``, next to a parameter
    for the logger itself, which is ``_Logger__self`` after name mangling.
    A key of that name cannot reach ``bind`` as a keyword argument. A
    positional-only parameter, such as a receiver before ``/``, takes no
    keyword, so a key of its name lands in ``**kwargs`` and is not
    reserved (PR4-R8-02).

    Args:
        bind: The ``bind`` method of the logger, as it is called.

    Returns:
        The names that ``bind(**values)`` cannot take as keys. Empty when
        ``bind`` is not a Python function or a bound method of one by its
        type, whatever ``__class__`` it reports (PR4-R9-8).
    """
    # The types decide and their own descriptors are read, so a `__class__`
    # or `__code__` that an object reports does not count (PR4-R9-8).
    if issubclass(type(bind), types.MethodType):
        bind = types.MethodType.__dict__['__func__'].__get__(bind)
    if not issubclass(type(bind), types.FunctionType):
        return frozenset()
    code: typing.Any = types.FunctionType.__dict__['__code__'].__get__(bind)
    if not issubclass(type(code), types.CodeType):
        return frozenset()

    count: int = code.co_argcount + code.co_kwonlyargcount
    return frozenset(code.co_varnames[code.co_posonlyargcount : count])


def _extra_pairs(extra: object) -> list[tuple[str, object]]:
    """Return the entries of ``extra`` once, with keys of plain ``str``.

    The entries decide, not the truth value of the mapping, so a mapping
    with entries whose ``__bool__`` is false keeps them, and an empty
    mapping has none (PR85-R9-EXTRA). A key of a ``str`` subclass is
    copied to the text it stores (PR4-R9-4).

    Args:
        extra: The ``extra`` of a log call that is not ``None``. Any
            object, as the caller may pass one that the annotation does not
            allow.

    Returns:
        The pairs of ``extra`` in its order.

    Raises:
        TypeError: When ``extra`` is not a mapping or when one of its keys
            is not a ``str``, before anything is logged (PR4-R9-1).
    """
    # The real class decides, as `isinstance` would ask for `__class__`.
    if not issubclass(type(extra), collections.abc.Mapping):
        raise TypeError(
            f'extra must be a mapping, got {type_name(extra)}: {shown(extra)}'
        )

    mapping: collections.abc.Mapping[object, object] = typing.cast(
        collections.abc.Mapping[object, object], extra
    )
    pairs: list[tuple[str, object]] = []
    # A list first, so no key is hashed before it is a plain `str`, and the
    # entries are read once.
    for key, value in list(mapping.items()):
        if not issubclass(type(key), str):
            raise TypeError(f'extra key {shown(key)} is not a str')
        # The stored text, so the check of `_bind_extra` and `bind` see the
        # same name and no `__hash__` or `__eq__` of a `str` subclass runs.
        # A plain `str` is that text already.
        text: typing.Any = key
        name: str = text if type(text) is str else str.__add__(text, '')
        pairs.append((name, value))

    return pairs


def _bind_extra(
    target: loguru.Logger, pairs: list[tuple[str, object]]
) -> loguru.Logger:
    """Return ``target`` with ``pairs`` bound to its records.

    ``bind`` puts the values into the record before any patcher runs, so a
    patcher of the core or of ``target`` sees every one of them and can
    redact it. A key with the name of a parameter of ``bind`` itself
    cannot be passed that way, and no public `loguru` API adds a value
    before those patchers run, so such a key is rejected.

    Args:
        target: The `loguru` logger.
        pairs: The entries of ``extra`` from ``_extra_pairs``.

    Returns:
        A logger for this one call.

    Raises:
        TypeError: When a key is the name of a parameter of ``bind``,
            before anything is logged.
    """
    # One lookup, so the names are those of the method that is called.
    bind: collections.abc.Callable[..., loguru.Logger] = target.bind
    reserved: frozenset[str] = _bind_parameters(bind)
    values: dict[str, object] = {}
    for name, value in pairs:
        if name in reserved:
            raise TypeError(
                f'extra key {shown(name)} is the name of a parameter of '
                'the loguru bind method and cannot be bound'
            )
        values[name] = value

    return bind(**values)


def _is_forwarded(
    msg: object,
    args: tuple[object, ...],
    exc_info: _ExcInfoType,
    pairs: list[tuple[str, object]] | None,
) -> bool:
    """Return whether a log call can go to `loguru` exactly as it came.

    That is a call that `loguru` understands without translation: any
    message without positional arguments, or a string with a ``{`` in it,
    and no ``exc_info`` or ``extra`` to attach. Version 4.2.2 handed these
    calls to the logger of the class as they were, and they still go that
    way. Only an ``exc_info`` of ``None``, the default, counts as no
    ``exc_info``. An explicit ``False`` asks for no traceback, which the
    logger of the class may attach by its own options, so it is
    translated.

    Args:
        msg: The message of the log call.
        args: The positional arguments for the message.
        exc_info: The ``exc_info`` of the log call.
        pairs: The entries of the ``extra`` of the log call from
            ``_extra_pairs``, or ``None`` without ``extra``. An empty
            mapping has no entries and is forwarded (PR85-R9-EXTRA).

    Returns:
        ``True`` when the call needs no translation.
    """
    # The test of `_is_loguru_message`, written out because this runs on
    # every log call and a call costs as much as the test.
    # The type and the stored text decide, not the `__class__` that
    # `isinstance` asks for or the `__contains__` of a subclass (PR4-R9-6).
    if exc_info is not None or pairs:
        return False

    if not args:
        return True

    text: typing.Any = msg
    return issubclass(type(text), str) and str.__contains__(text, '{')


def _is_loguru_message(msg: object, args: tuple[object, ...]) -> bool:
    """Return whether `loguru` formats ``msg`` with ``args`` by itself.

    Without positional arguments there is nothing to format, and `loguru`
    converts a message that is not a string on its own. With arguments it
    needs a string for ``str.format``, and a string without a ``{`` is a
    ``%`` message.

    Args:
        msg: The message of the log call.
        args: The positional arguments for the message.

    Returns:
        ``True`` when the message and its arguments are for `loguru`.
    """
    # The type and the stored text decide, not the `__class__` that
    # `isinstance` asks for or the `__contains__` of a subclass (PR4-R9-6).
    if not args:
        return True

    text: typing.Any = msg
    return issubclass(type(text), str) and str.__contains__(text, '{')


#: The defaults of the keywords of the log methods.
_DEFAULTS: dict[str, typing.Any] = {
    'exc_info': None,
    'stack_info': False,
    'stacklevel': 1,
    'extra': None,
}
#: The defaults of the keywords of ``exception``.
_EXCEPTION_DEFAULTS: dict[str, typing.Any] = {**_DEFAULTS, 'exc_info': True}


def _handed_on(
    cls: type,
    name: str,
    positional: tuple[object, ...],
    keywords: dict[str, typing.Any],
    defaults: dict[str, typing.Any],
) -> bool:
    """Hand a log call on to the class after ``Logurud``, if it logs there.

    A class that inherits ``Logurud`` and then ``Logged`` logs through
    `logging`, as in 4.2.2. A ``Logurud`` method is still reached through
    a ``super()`` call of a method that such a class defines itself
    (PR85-R11-LOGGER-SUPER), and the call goes on to the next class after
    ``Logurud`` in the MRO of the class, where 4.2.2, whose ``Logurud``
    had no such method, sent it (PR85-R12-LOGGER-MRO). When that is the
    method of ``LoggerBase``, it gets every keyword and a ``stacklevel``
    that skips this function and the ``Logurud`` method, so the record
    names the caller of the ``Logurud`` method.
    An override in between gets the arguments of the caller as they are:
    a keyword only when it differs from its default.

    Args:
        cls: The class whose log method was called.
        name: The name of the log method.
        positional: The positional arguments of the call.
        keywords: The keyword arguments of the call, all of them.
        defaults: The defaults of those keywords.

    Returns:
        Whether the call was handed on, ``False`` when ``cls`` logs
        through `loguru`.
    """
    if backend(cls) is Logurud:
        return False

    proxy: typing.Any = super(Logurud, typing.cast(typing.Any, cls))
    method: typing.Any = getattr(proxy, name)
    standard: typing.Any = vars(logger_module.LoggerBase)[name].__func__
    if getattr(method, '__func__', None) is standard:
        # Up past this function and the `Logurud` method.
        keywords = {**keywords, 'stacklevel': keywords['stacklevel'] + 2}
    else:
        keywords = {
            key: value
            for key, value in keywords.items()
            if not _is_default(value, defaults[key])
        }
    method(*positional, **keywords)
    return True


def _is_default(value: object, default: object) -> bool:
    """Return whether ``value`` is the default ``default`` of a keyword.

    The defaults are ``None``, ``True``, ``False`` and ``1``. The type
    decides, so no method of the value runs.

    Args:
        value: The value that the caller passed or left.
        default: The default of the keyword.

    Returns:
        Whether ``value`` is that default.
    """
    if type(default) is int:
        return type(value) is int and value == default
    return value is default


def _as_is(value: object) -> collections.abc.Callable[[], object]:
    """Return a function that returns ``value``.

    A lazy `loguru` call calls every keyword argument to get its value. A
    keyword value wrapped by this function reaches the record as it is.

    Args:
        value: The value of a keyword argument.

    Returns:
        A function without arguments that returns ``value``.
    """

    def get() -> object:
        """Return the value as it was given."""
        return value

    return get


class Logurud(logger_module.LoggerBase, DefaultLogger):
    """
    A class that extends `LoggerBase` and uses `loguru` for logging.

    The log methods take the arguments of the `logging` methods and hand
    them to `loguru` in its own terms:

    - A message with a ``{`` in it is a `loguru` message. Positional
      arguments are formatted into it with ``str.format``, by `loguru`.
      A message counts as a string by its type, not by the ``__class__``
      that it reports, and a ``str`` subclass by its stored text. When the
      call is translated, for its ``extra`` or ``exc_info``, `loguru`
      formats a plain copy of that text, without the ``format`` of the
      subclass.
    - Any other message that comes with positional arguments is a `logging`
      message and is formatted with ``%``. As in `logging`, a single
      non-empty mapping is the operand itself, so
      ``info('%(id)s', {'id': 5})`` logs ``5``. Arguments that do not fit
      the message raise the error of the ``%`` operator.
    - A message without positional arguments is logged as written. One
      that is not a string is handed to `loguru` as the object it is.
    - A message that the log method formats itself, which is a ``%``
      message or a message object with positional arguments, is converted
      with ``str()`` once, and formatted, when `loguru` emits the record.
      A ``str`` subclass is formatted from its stored text, the text that
      decided its style, without its own ``__str__``.
      The ``template`` of such a record is ``'{}'``. A call that `loguru`
      rejects before it builds the record converts nothing and so raises
      nothing, as a filtered `logging` call does. That is a call below the
      level of every sink, from a module that `loguru` has disabled, or
      without any sink. The ``filter`` of a sink runs after the message
      has been formatted, so a call that only a sink filter rejects is
      converted and formatted all the same, and raises what the formatting
      raises.
    - ``extra`` is bound to the record with ``bind(**extra)``, so the
      patchers of the core and of a logger from the class body see every
      value. A key with the name of a parameter of ``bind`` itself that a
      keyword can reach, which is ``_Logger__self``, cannot be passed that
      way and raises ``TypeError`` before anything is logged. So does an
      ``extra`` that is not a mapping, also a false one such as ``[]``, or
      a key of it that is not a ``str``. The entries of the mapping,
      read once, decide, not its truth value, and an empty mapping counts
      as no ``extra``.
    - ``exc_info`` is passed on as ``opt(exception=exc_info)``.
    - ``log()`` logs the five standard `logging` levels under the `loguru`
      level of the same name, so ``log(logging.INFO, ...)`` is an ``INFO``
      record. Any other number and the name of a level are passed on as
      they are. A level that is not an ``int`` or a ``str`` raises
      ``TypeError`` before `loguru` is called: ``log(20.0, ...)`` never
      logs.
    - ``stack_info`` and ``stacklevel`` are ignored, `loguru` has no
      counterpart for them.
    - What ``_log_kwargs`` returns goes to `loguru` as keyword arguments,
      with every call, which `loguru` formats the message with and adds
      to the ``extra`` of the record. A message object with positional
      arguments and a ``{`` in its text is formatted with them by the log
      method, next to the positional arguments. ``_log_kwargs`` returns
      nothing here, and a subclass can override it to send keywords of
      its own.

    A call that `loguru` understands as it is, goes to the logger of the
    class untouched: a message without positional arguments or a string
    with a ``{`` in it, with an ``exc_info`` of ``None`` and without
    ``extra``, and ``exception()`` with its default ``exc_info``. Every
    ``opt()`` option of a `loguru` logger from the class body counts for
    those calls, ``record``, ``lazy``, ``raw``, ``colors`` and ``depth``
    included. The log method is one frame between the caller and `loguru`,
    so such a logger needs ``opt(depth=1)`` to name the caller in its
    records, as the default logger has.

    A call that has to be translated, which is ``%`` formatting, an
    ``exc_info`` other than ``None`` or an ``extra``, goes through
    ``opt()`` with the options of the log method itself. It names the
    caller, and of a logger from the class body it keeps the bound values
    and the patchers, not the other ``opt()`` options. So
    ``exc_info=False`` leaves the traceback out also for a logger from the
    class body with ``opt(exception=True)``, which attaches it when
    ``exc_info`` is left out.

    Attributes:
        logger (loguru.Logger): The `loguru` logger instance.
    """

    if typing.TYPE_CHECKING:
        logger: loguru.Logger

    @classmethod
    def _create_logger(cls) -> loguru.Logger:
        """Create the `loguru` logger of this class.

        Returns:
            The `loguru` logger, one frame up as it was in 4.2.2.
        """
        return loguru.logger.opt(depth=1)

    @classmethod
    def _log_kwargs(
        cls,
        exc_info: _ExcInfoType,
        stack_info: bool,
        stacklevel: int,
        extra: collections.abc.Mapping[str, object] | None,
    ) -> dict[str, typing.Any]:
        """Return the keyword arguments for the `loguru` logger: none.

        Every log method calls this once, with the arguments of the call,
        and passes what it returns to `loguru` as keyword arguments, which
        `loguru` formats the message with and adds to the ``extra`` of the
        record. A subclass can override it to send keywords of its own, as
        in 4.2.2. The ``exc_info`` and ``extra`` of the caller are
        translated by the log methods themselves, and `loguru` has no
        counterpart for ``stack_info`` and ``stacklevel``. The log method
        looks ``cls.logger`` up before it calls this, as in 4.2.2, so an
        override that assigns another logger changes the next call.

        Args:
            exc_info: The ``exc_info`` of the log call.
            stack_info: The ``stack_info`` of the log call.
            stacklevel: The ``stacklevel`` of the log call.
            extra: The ``extra`` of the log call.

        Returns:
            An empty dict.
        """
        return {}

    @classmethod
    def _emit(
        cls,
        target: loguru.Logger,
        method: _Method,
        level: tuple[int | str, ...],
        msg: object,
        args: tuple[object, ...],
        exc_info: _ExcInfoType,
        pairs: list[tuple[str, object]] | None,
        keywords: dict[str, typing.Any],
    ) -> None:
        """Log one message on the `loguru` logger of the class.

        No keyword arguments reach `loguru`, because it runs ``str.format``
        over the message as soon as a call has any, and a message with a
        brace in it would be a broken format string.

        This is the path of a call that needs translation, or that the
        log method does not hand on itself. The options of ``opt()`` are
        set here, which resets the ones of a logger from the class body.

        The severity methods call the `loguru` method of the same name and
        ``exception`` calls ``error``, as their forwarded calls do, so a
        keyword of ``_log_kwargs`` that has the name of a parameter of the
        generic ``Logger.log``, such as ``_Logger__level``, reaches the
        record as it does for a forwarded call. Only ``Logurud.log`` calls
        ``Logger.log``.

        Nothing is converted or formatted here. A message that `loguru`
        can take as it is, goes to `loguru` as it is, with its template.
        A ``%`` message with arguments and a message object with arguments
        go in as a callable under the message ``'{}'``, which is then the
        template of the record. `loguru` calls it once it has decided to
        emit the record, so a call below the level of every sink costs no
        ``str()``.

        Args:
            target: The logger of the class when the call began, looked up
                before ``_log_kwargs`` ran, as in 4.2.2.
            method: The name of the `loguru` method to call.
            level: The level for ``Logger.log``, as its only item, and
                empty for a severity method.
            msg: The message.
            args: The positional arguments for the message.
            exc_info: The exception to attach, in any form that `logging`
                takes. Nothing is attached for a false value.
            pairs: The entries of ``extra`` to bind to the record, from
                ``_extra_pairs``.
            keywords: The keyword arguments from ``_log_kwargs`` for
                `loguru`.

        Raises:
            TypeError: When ``args`` do not fit a ``%`` message and the
                record is emitted, or when a key of ``extra`` is the name
                of a parameter of ``bind``.
        """
        if pairs:
            target = _bind_extra(target, pairs)

        exception: _ExcInfoType = exc_info or None
        if _is_loguru_message(msg, args):
            log: collections.abc.Callable[..., None] = getattr(
                target.opt(depth=_DEPTH, exception=exception), method
            )
            # A `str` subclass with arguments is formatted by `loguru` with
            # its own `format`. The stored text decided the style, so a
            # plain copy of it is formatted (PR85-R11-LOGGER-BRACE). A
            # call that is forwarded unchanged keeps the message (B12).
            message: object = msg
            if args and type(msg) is not str:
                message = str.__add__(typing.cast(str, msg), '')
            log(*level, message, *args, **keywords)
            return

        def render() -> str:
            """Return the text of the record, from the stored text.

            A ``str`` subclass gives the text that ``_is_loguru_message``
            read, never its own ``__str__``, which could pick another
            formatting style (PR85-R10-LOGGER-02). Any other message is
            converted by one ``str(msg)``.
            """
            text: str = (
                str.__add__(typing.cast(str, msg), '')
                if issubclass(type(msg), str)
                else str(msg)
            )
            return _render(text, args, keywords)

        lazy: dict[str, collections.abc.Callable[[], object]] = {
            key: _as_is(value) for key, value in keywords.items()
        }
        lazy_log: collections.abc.Callable[..., None] = getattr(
            target.opt(depth=_DEPTH, exception=exception, lazy=True), method
        )
        lazy_log(*level, '{}', render, **lazy)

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
        """Log ``msg`` at ``DEBUG`` level on the `loguru` logger."""
        if _handed_on(
            cls,
            'debug',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.debug(msg, *args, **keywords)
        else:
            cls._emit(
                target, 'debug', (), msg, args, exc_info, pairs, keywords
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
        """Log ``msg`` at ``INFO`` level on the `loguru` logger."""
        if _handed_on(
            cls,
            'info',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.info(msg, *args, **keywords)
        else:
            cls._emit(target, 'info', (), msg, args, exc_info, pairs, keywords)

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
        """Log ``msg`` at ``WARNING`` level on the `loguru` logger."""
        if _handed_on(
            cls,
            'warning',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.warning(msg, *args, **keywords)
        else:
            cls._emit(
                target, 'warning', (), msg, args, exc_info, pairs, keywords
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
        """Log ``msg`` at ``ERROR`` level on the `loguru` logger."""
        if _handed_on(
            cls,
            'error',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.error(msg, *args, **keywords)
        else:
            cls._emit(
                target, 'error', (), msg, args, exc_info, pairs, keywords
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
        """Log ``msg`` at ``CRITICAL`` level on the `loguru` logger."""
        if _handed_on(
            cls,
            'critical',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.critical(msg, *args, **keywords)
        else:
            cls._emit(
                target, 'critical', (), msg, args, exc_info, pairs, keywords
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
        if _handed_on(
            cls,
            'exception',
            (msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _EXCEPTION_DEFAULTS,
        ):
            return

        # The ``stacklevel`` that 4.2.2 passed on for `logging`.
        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info,
            stack_info,
            stacklevel + _EXCEPTION_FRAMES,
            extra,
        )
        # With its default `exc_info` this is the `exception` of `loguru`.
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if exc_info is True and _is_forwarded(msg, args, None, pairs):
            target.exception(msg, *args, **keywords)
        else:
            cls._emit(
                target, 'error', (), msg, args, exc_info, pairs, keywords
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
        """Log ``msg`` at the integer ``level`` on the `loguru` logger.

        The level is checked here, because `loguru` looks a level up among
        the ones it has seen before it checks the type: once level 20 has
        been logged it takes ``20.0`` as well. Only an ``int`` is looked
        up among the `logging` levels. An ``int`` or ``str`` subclass
        counts by the value it stores, and none of its methods is called.

        Raises:
            TypeError: When ``level`` is not an ``int`` or a ``str``, also
                when no sink would take the record. The message shows the
                level without running any code of it.
        """
        if _handed_on(
            cls,
            'log',
            (level, msg, *args),
            {
                'exc_info': exc_info,
                'stack_info': stack_info,
                'stacklevel': stacklevel,
                'extra': extra,
            },
            _DEFAULTS,
        ):
            return

        # The annotation is a promise of the caller, the check is for the
        # rest. A bool is an int here, as it is for `logging`, and `loguru`
        # takes the name of a level as well. The type of the value decides,
        # not the `__class__` that `isinstance` would ask the value for.
        # `Any` instead of casts, which would cost calls on every use.
        supplied: typing.Any = level
        if not issubclass(type(supplied), (int, str)):
            raise TypeError(
                'level must be an int or a str, got '
                f'{type_name(supplied)}: {shown(supplied)}'
            )

        # A plain copy of the stored level, so neither the lookup below
        # nor `loguru` runs a method of an `int` or `str` subclass.
        # `int.__add__` and `str.__add__` read the stored value on PyPy
        # too, where `int.__int__` calls the subclass and `str.__str__`
        # gives a `str` with the length that the subclass reports.
        # A plain `int` or `str` is used as it is, without a copy.
        name: int | str
        number: int
        if type(supplied) is str:
            name = supplied
        elif type(supplied) is int:
            number = supplied
            name = _LEVEL_NAMES.get(number, number)
        elif issubclass(type(supplied), int):
            number = int.__add__(supplied, 0)
            name = _LEVEL_NAMES.get(number, number)
        else:
            name = str.__add__(supplied, '')

        target: loguru.Logger = cls.logger
        keywords: dict[str, typing.Any] = cls._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        pairs: list[tuple[str, object]] | None = (
            None if extra is None else _extra_pairs(extra)
        )
        if _is_forwarded(msg, args, exc_info, pairs):
            target.log(name, msg, *args, **keywords)
        else:
            cls._emit(
                target, 'log', (name,), msg, args, exc_info, pairs, keywords
            )

    def __new__(cls, *args: typing.Any, **kwargs: typing.Any) -> Logurud:
        """
        Creates a new instance of `Logurud`.

        Args:
            *args (typing.Any): Variable length argument list.
            **kwargs (typing.Any): Arbitrary keyword arguments.

        Returns:
            Logurud: A new instance of `Logurud`.
        """
        return logger_module._create_instance(  # pyright: ignore[reportPrivateUsage]
            super().__new__, cls, args, kwargs
        )
