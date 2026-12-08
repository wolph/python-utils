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
from ._class_logger import DefaultLogger, Marker, marker, same_order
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
#: Frames between the `loguru` call in ``Logurud._emit`` or ``_translated``
#: and the caller of a log method: that function and the log method.
_DEPTH: int = 2
#: The same frames for a call that ``LoggerBase`` translates after an
#: override: ``_emit``, ``_python_utils_translate`` and the ``LoggerBase``
#: method, whose caller is the override, as 4.2.2 named it.
_BOTTOM_DEPTH: int = 3
#: The `loguru` method that ``Logurud._emit`` calls: the severity method of
#: the same name, or the generic ``log`` for ``Logurud.log``.
_Method: typing.TypeAlias = typing.Literal[
    'debug', 'info', 'warning', 'error', 'critical', 'log'
]
#: The level that each severity method of `loguru` passes on.
_METHOD_LEVELS: dict[str, str] = {
    'debug': 'DEBUG',
    'info': 'INFO',
    'warning': 'WARNING',
    'error': 'ERROR',
    'critical': 'CRITICAL',
}
#: The class of ``loguru.logger``, whose private state ``_rejected`` reads.
_LOGGER_CLASS: type = type(loguru.logger)
#: The types of a bound method, a function and a code object, read once for
#: the lookup of every log call and the check of every ``extra``.
_MethodType: type[types.MethodType] = types.MethodType
_FunctionType: type[types.FunctionType] = types.FunctionType
_CodeType: type[types.CodeType] = types.CodeType
#: The plain ``dict``, typed for the ``extra`` that the log methods check.
_DictType: type[dict[str, typing.Any]] = dict
#: The last code object of a ``bind`` that ``_bind_parameters`` read, and
#: the names that it reserves.
_last_bind_parameters: tuple[types.CodeType | None, frozenset[str]] = (
    None,
    frozenset(),
)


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
    if len(args) == 1:
        (first,) = args
        kind: type = type(first)
        # A plain `dict` is a mapping. Any other type asks the ABC, as a
        # builtin type can be registered as a mapping as well.
        if kind is dict:
            if first:
                (operand,) = args
        elif isinstance(first, collections.abc.Mapping) and first:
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
    global _last_bind_parameters
    # The types decide, so a `__class__` or `__code__` that an object
    # reports does not count (PR4-R9-8). None of the three types can be
    # subclassed, so an identity check is the whole test, and an attribute
    # of an object of exactly that type is read by the descriptor of the
    # type, which comes before anything else.
    function: typing.Any = bind
    if type(function) is _MethodType:
        function = function.__func__
    if type(function) is not _FunctionType:
        return frozenset()
    code: typing.Any = function.__code__
    if type(code) is not _CodeType:
        return frozenset()

    # A code object never changes, so the names of the last one are kept.
    last: tuple[types.CodeType | None, frozenset[str]] = _last_bind_parameters
    if last[0] is code:
        return last[1]

    count: int = code.co_argcount + code.co_kwonlyargcount
    names: frozenset[str] = frozenset(
        code.co_varnames[code.co_posonlyargcount : count]
    )
    _last_bind_parameters = (code, names)
    return names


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
    # A plain `dict` is a mapping without asking the ABC.
    kind: type = type(extra)
    if kind is not dict and not issubclass(kind, collections.abc.Mapping):
        raise TypeError(
            f'extra must be a mapping, got {type_name(extra)}: {shown(extra)}'
        )

    # `Any` instead of a cast, which would cost a call on every use.
    mapping: typing.Any = extra
    # A list first, so no key is hashed before it is a plain `str`, and the
    # entries are read once.
    entries: typing.Any = list(mapping.items())
    if kind is dict:
        # The entries of a plain `dict` are pairs already, and with keys of
        # plain `str` they are the answer as they are.
        for key, _ in entries:
            if type(key) is not str:
                break
        else:
            return entries  # type: ignore[no-any-return]

    pairs: list[tuple[str, object]] = []
    for key, value in entries:
        # A plain `str` is the text it stores already.
        if type(key) is str:
            pairs.append((key, value))
            continue
        if not issubclass(type(key), str):
            raise TypeError(f'extra key {shown(key)} is not a str')
        # The stored text, so the check of `_checked_bind` and `bind` see the
        # same name and no `__hash__` or `__eq__` of a `str` subclass runs.
        pairs.append((str.__add__(key, ''), value))

    return pairs


def _checked_bind(
    target: loguru.Logger, pairs: list[tuple[str, object]]
) -> collections.abc.Callable[..., loguru.Logger]:
    """Return the ``bind`` of ``target`` once the keys of ``pairs`` fit it.

    ``bind`` puts the values into the record before any patcher runs, so a
    patcher of the core or of ``target`` sees every one of them and can
    redact it. A key with the name of a parameter of ``bind`` itself
    cannot be passed that way, and no public `loguru` API adds a value
    before those patchers run, so such a key is rejected.

    Args:
        target: The `loguru` logger.
        pairs: The entries of ``extra`` from ``_extra_pairs``.

    Returns:
        The ``bind`` method, looked up once. ``bind(**dict(pairs))`` is the
        logger for this one call.

    Raises:
        TypeError: When a key is the name of a parameter of ``bind``,
            before anything is logged.
    """
    # One lookup, so the names are those of the method that is called.
    bind: collections.abc.Callable[..., loguru.Logger] = target.bind
    reserved: frozenset[str] = _bind_parameters(bind)
    for name, _ in pairs:
        if name in reserved:
            raise _reserved_key_error(name)

    return bind


def _reserved_key_error(name: str) -> TypeError:
    """Return the error for a key of ``extra`` that ``bind`` reserves.

    Args:
        name: The key, the name of a parameter of ``bind``.

    Returns:
        The ``TypeError`` that the log call raises.
    """
    return TypeError(
        f'extra key {shown(name)} is the name of a parameter of '
        'the loguru bind method and cannot be bound'
    )


def _plain_entries(
    extra: dict[str, object],
) -> list[tuple[str, object]] | None:
    """Return the entries of a plain ``dict`` when its keys are plain ``str``.

    The log methods call this before they look up ``_emit``, so the
    entries are taken at the moment ``_extra_pairs`` took them before
    (PR4-R9-1), and a change to ``extra`` after it is not seen. Only the
    exact type of each key is tested, so no ``__hash__`` or ``__eq__`` of
    the caller runs. With keys of plain ``str``, the entries are what
    ``_extra_pairs`` returns for a plain ``dict``.

    Args:
        extra: The ``extra`` of the log call, a plain ``dict``.

    Returns:
        The pairs of ``extra`` in its order, empty for an empty ``dict``,
        or ``None`` when a key is of another type. The log method hands
        both of the last two to ``_extra_pairs``.
    """
    # The annotation is a promise of the caller, the type of each key
    # decides.
    entries: list[tuple[str, object]] = list(extra.items())
    for key, _ in entries:
        if type(key) is not str:
            return None
    return entries


def _checked_extra(
    target: loguru.Logger,
    entries: list[tuple[str, object]],
) -> None:
    """Make the checks of ``_emit`` for the ``extra`` of a dropped call.

    The log methods call this for the entries from ``_plain_entries``,
    once ``_dropped`` has found that `loguru` drops the call, so it raises
    what ``_checked_bind`` raised in ``_emit``. ``target.bind`` is read
    once, as in ``_checked_bind``.

    Args:
        target: The logger of the class, of the exact class of
            ``loguru.logger``, as ``_dropped`` checked.
        entries: The pairs of ``extra`` from ``_plain_entries``.

    Raises:
        TypeError: When a key is the name of a parameter of ``bind``.
    """
    bind: typing.Any = target.bind
    # The cache of `_bind_parameters` read here, as a call of it costs more
    # than the rest of this check.
    last: tuple[types.CodeType | None, frozenset[str]] = _last_bind_parameters
    function: typing.Any = bind.__func__ if type(bind) is _MethodType else None
    reserved: frozenset[str] = (
        last[1]
        if type(function) is _FunctionType and function.__code__ is last[0]
        else _bind_parameters(bind)
    )
    # Plain `str` keys and names, so the test runs no code of the caller.
    for key, _ in entries:
        if key in reserved:
            raise _reserved_key_error(key)


def _rejected(
    target: object,
    level: int | str,
    exc_info: object,
    keywords: dict[str, typing.Any],
) -> bool:
    """Return whether `loguru` drops a record of ``level`` before building it.

    These are the first checks of ``Logger._log`` in `loguru`: no sink at
    all, or a level below the lowest level of every sink. `loguru` returns
    from them without looking at the message, its arguments, the options
    or the bound values, so a translated call that they reject needs no
    ``bind()`` and no ``opt()`` either.

    Only a call that nothing can change counts. Keywords go to `loguru`,
    which binds them and can fail on a duplicate argument first
    (PR85-R16-LOGURU-KEYWORD). The truth test of an ``exc_info`` other
    than ``None``, a ``bool`` or an exact ``tuple`` can run code, such as
    adding a sink, before `loguru` checks its sinks
    (PR85-R16-LOGURU-REENTRANT-SINK).

    The checks read private attributes of `loguru`, so they are made only
    for a logger of the exact class of ``loguru.logger``. A level that
    `loguru` has not seen yet is left to `loguru`, which checks it and
    remembers it. Any other shape of those attributes counts as not
    rejected, and the call takes the full path.

    Args:
        target: The logger of the class.
        level: The level that the `loguru` method passes on: the name of
            the level of a severity method, or the level of ``log``.
        exc_info: The ``exc_info`` of the log call.
        keywords: The keyword arguments from ``_log_kwargs``.

    Returns:
        ``True`` only when `loguru` would drop the record unseen.
    """
    if (
        type(target) is not _LOGGER_CLASS
        or type(keywords) is not dict
        or keywords
        or not (
            exc_info is None
            or type(exc_info) is bool
            or type(exc_info) is tuple
        )
    ):
        return False

    logger: typing.Any = target
    try:
        core: typing.Any = logger._core
        if not core.handlers:
            return True
        number: typing.Any = core.levels_lookup[level][2]
        return bool(number < core.min_level)
    except (AttributeError, KeyError, TypeError, IndexError):
        return False


def _dropped(
    target: object,
    level: int | str,
    exc_info: object,
    keywords: dict[str, typing.Any],
) -> bool:
    """Return whether `loguru` drops a translated call, for the plain case.

    The checks of ``_rejected``, made by the log methods before they hand
    a translated call to ``_emit``, so a call that `loguru` drops costs no
    call of ``_emit``. Only the plain case counts: a logger of the exact
    class of ``loguru.logger``, no keywords, an ``exc_info`` whose truth
    test runs no code, a plain ``dict`` of sinks and of levels, and plain
    ``int`` level numbers, so no code of the caller runs here and nothing
    is compared that ``_emit`` would compare in its own frame. Anything
    else returns ``False`` and ``_emit`` decides, as before.

    Args:
        target: The logger of the class.
        level: The level that the `loguru` method passes on.
        exc_info: The ``exc_info`` of the log call.
        keywords: The keyword arguments from ``_log_kwargs``.

    Returns:
        ``True`` only when `loguru` would drop the record unseen.
    """
    if (
        type(target) is not _LOGGER_CLASS
        or type(keywords) is not dict
        or keywords
        or not (
            exc_info is None
            or type(exc_info) is bool
            or type(exc_info) is tuple
        )
    ):
        return False

    logger: typing.Any = target
    number: object
    minimum: object
    try:
        core: typing.Any = logger._core
        handlers: object = core.handlers
        # Only the plain `dict` of `loguru` is tested, so its truth test
        # runs no code.
        if type(handlers) is not dict:
            return False
        if not handlers:
            return True
        # The read of `_rejected`. A level that `loguru` has not seen yet
        # is left to `loguru`.
        number = core.levels_lookup[level][2]
        minimum = core.min_level
    except (AttributeError, KeyError, TypeError, IndexError):
        return False
    # Plain numbers only, so no `__lt__` of the caller runs here instead
    # of in `_emit`.
    if type(number) is not int or type(minimum) is not int:
        return False
    return number < minimum


def _undecided(target: object, level: int | str, keywords: object) -> bool:
    """Return whether ``_dropped`` could not tell for a plain call.

    That is a call that ``_dropped`` would check, a logger of the exact
    class of ``loguru.logger`` without keywords, whose sinks or levels are
    not of the plain types that it compares. ``_emit`` decides such a call
    in its own frame, as before.

    Args:
        target: The logger of the class.
        level: The level that the `loguru` method passes on.
        keywords: The keyword arguments from ``_log_kwargs``.

    Returns:
        ``True`` only for a plain call that ``_dropped`` left undecided.
    """
    if type(target) is not _LOGGER_CLASS or type(keywords) is not dict:
        return False
    if keywords:
        return False

    logger: typing.Any = target
    number: object
    minimum: object
    try:
        core: typing.Any = logger._core
        if type(core.handlers) is not dict:
            return True
        number = core.levels_lookup[level][2]
        minimum = core.min_level
    except (AttributeError, KeyError, TypeError, IndexError):
        return True
    return type(number) is not int or type(minimum) is not int


def _translated(
    target: loguru.Logger,
    method: _Method,
    level: tuple[int | str, ...],
    name: int | str,
    msg: object,
    args: tuple[object, ...],
    exc_info: _ExcInfoType,
    keywords: dict[str, typing.Any],
) -> bool:
    """Log a translated call without ``extra`` as ``Logurud._emit`` does.

    The log methods call this in place of ``_emit`` for a class without
    an ``_emit`` of its own, once ``_dropped`` has not dropped the call,
    so the call costs no second check of the sinks in ``_rejected`` and
    no ``_is_loguru_message``. An ``exc_info`` other than ``None``, a
    ``bool`` or an exact ``tuple``, which ``_dropped`` leaves alone, is
    tested for its truth once, as ``_emit`` does, and goes on to
    ``opt()`` as it did there, so `loguru` looks at its sinks after the
    truth test (PR85-R16-LOGURU-REENTRANT-SINK). The `loguru` call is
    made here, one frame below the log method, as in ``_emit``.

    Args:
        target: The logger of the class, looked up first.
        method: The name of the `loguru` method to call.
        level: The level for ``Logger.log``, as its only item, and empty
            for a severity method.
        name: The level that the `loguru` method passes on.
        msg: The message.
        args: The positional arguments for the message.
        exc_info: The ``exc_info`` of the log call.
        keywords: The keyword arguments from ``_log_kwargs``.

    Returns:
        ``False`` for a call that ``_undecided`` leaves to ``_emit``.
        ``True`` when the call went to `loguru` here.

    Raises:
        TypeError: When ``args`` do not fit a ``%`` message and the
            record is emitted.
    """
    # The tail below is also in `Logurud._emit`: a fix to one goes to both.
    exception: _ExcInfoType
    if exc_info is None or type(exc_info) is bool or type(exc_info) is tuple:
        if _undecided(target, name, keywords):
            return False
        exception = exc_info or None
    else:
        # The truth test runs once, as in `_emit`, and `loguru` checks its
        # sinks after it, behind the same `opt()` call.
        exception = exc_info or None

    # The test of `_is_loguru_message`, written out with a plain `str`
    # first.
    text: typing.Any = msg
    braced: bool = (
        not args or '{' in text
        if type(text) is str
        else not args
        or (issubclass(type(text), str) and str.__contains__(text, '{'))
    )
    if braced:
        log: collections.abc.Callable[..., None] = getattr(
            target.opt(depth=_DEPTH, exception=exception), method
        )
        # A `str` subclass with arguments is formatted from a plain copy of
        # its stored text, as in `_emit` (PR85-R11-LOGGER-BRACE).
        message: object = msg
        if args and type(text) is not str:
            message = str.__add__(text, '')
        log(*level, message, *args, **keywords)
        return True

    def render() -> str:
        """Return the text of the record, as the ``render`` of ``_emit``.

        A ``str`` subclass gives its stored text, never its own
        ``__str__`` (PR85-R10-LOGGER-02).
        """
        stored: str = (
            str.__add__(text, '') if issubclass(type(text), str) else str(text)
        )
        return _render(stored, args, keywords)

    lazy_log: collections.abc.Callable[..., None] = getattr(
        target.opt(depth=_DEPTH, exception=exception, lazy=True), method
    )
    if type(keywords) is dict and not keywords:
        lazy_log(*level, '{}', render)
        return True
    lazy: dict[str, collections.abc.Callable[[], object]] = {
        key: _as_is(value) for key, value in keywords.items()
    }
    lazy_log(*level, '{}', render, **lazy)
    return True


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


#: A log method, as ``_steps_aside`` takes and returns it.
_LogMethod = typing.TypeVar('_LogMethod')
if typing.TYPE_CHECKING:
    _ClassMethod = classmethod[typing.Any, ..., typing.Any]
else:
    # `classmethod` takes no subscript at run time.
    _ClassMethod = classmethod


class _AsideMethod(_ClassMethod):
    """A log method of ``Logurud`` that steps aside for a later backend.

    A class that inherits ``Logurud`` and then ``Logged`` logs through
    `logging`, as in 4.2.2, and takes its log methods from the classes
    after ``Logurud``. A ``Logurud`` method is still reached through a
    ``super()`` call of a method that such a class defines itself
    (PR85-R11-LOGGER-SUPER). In 4.2.2 ``Logurud`` had no such method, so
    the call went on to the next class in the method resolution order,
    such as an override in between or ``LoggerBase`` itself
    (PR85-R12-LOGGER-MRO).

    The attribute lookup decides, before any argument is bound: for such
    a class this returns the method of the next class after ``Logurud``,
    bound as that lookup binds it, so the call reaches it with the
    arguments of the caller as they are, a message by keyword included,
    and without a frame in between (PR85-R13-LOGGER-KEYWORD-MESSAGE).

    A class that logs through `loguru` gets the same when a class between
    ``Logurud`` and ``LoggerBase`` overrides the method, as
    ``Intermediate(LoggerBase)`` in ``class Both(Logurud, Intermediate)``:
    4.2.2 ran that override, and ``LoggerBase`` translates the call for
    `loguru` once it gets there (PR85-R14-LOGGER-COOPERATIVE). Otherwise
    it is the classmethod it wraps, which translates the call itself.
    """

    def __init__(self, method: typing.Any) -> None:
        """Wrap the classmethod ``method`` and keep its metadata.

        Args:
            method: The classmethod, as ``wraps_classmethod`` returns it.
        """
        function: typing.Any = method.__func__
        source: object = method
        metadata: dict[str, typing.Any] = vars(source)
        super().__init__(function)
        vars(self).update(metadata)
        self._name: str = function.__name__

    def __get__(
        self, instance: object, owner: type | None = None, /
    ) -> typing.Any:
        """Return the method that a call through ``owner`` should reach.

        Args:
            instance: The instance that the method is looked up on, or
                ``None`` for a lookup on the class.
            owner: The class that the method is looked up on.

        Returns:
            The bound method of the next class after ``Logurud`` when the
            class logs through another backend, otherwise this method
            bound to the class.
        """
        # `Any`, so the attribute that `BACKEND` names is read without a
        # call of `getattr`.
        klass: typing.Any = type(instance) if owner is None else owner
        # `marker` inlined: this runs on every log call.
        found: Marker = klass._python_utils_backend
        order: tuple[type, ...] = klass.__mro__
        # PyPy builds a new tuple for every read of `__mro__`, so an equal
        # order counts as the same one.
        if found[0] is not order and not same_order(found[0], order):
            found = marker(klass)
        if found[1] is Logurud:
            # Mostly no class sits between `Logurud` and `LoggerBase`. The
            # method is bound as `classmethod` binds a function, without
            # the cost of `super()`, also when an override in between does
            # not define it.
            if not found[2]:
                return _MethodType(self.__func__, klass)
            if not _overridden(found[2], self._name):
                return _MethodType(self.__func__, klass)

        subject: typing.Any = klass if instance is None else instance
        return _after_logurud(subject, self._name)


def _after_logurud(subject: typing.Any, name: str) -> typing.Any:
    """Look ``name`` up after ``Logurud`` in the MRO of ``subject``.

    The search starts at the class after ``Logurud`` in the method
    resolution order of ``subject``, and the attribute of the first class
    that defines ``name`` is returned bound to ``subject``: what
    ``super()`` in a method of ``Logurud`` finds. It is a function of the
    module instead of a line in ``_AsideMethod.__get__``, because
    ``super`` is not called there with the class that encloses it.

    Args:
        subject: The class or instance that the method is looked up on,
            a subclass of ``Logurud`` or an instance of one. Typed as
            ``Any``, as pyrefly accepts no union of the two for ``super``.
        name: The name of the method.

    Returns:
        The attribute of the first class after ``Logurud`` in the method
        resolution order of ``subject`` that defines ``name``.
    """
    return getattr(super(Logurud, subject), name)


def _overridden(
    spaces: tuple[collections.abc.Mapping[str, object], ...], name: str
) -> bool:
    """Return whether one of the namespaces ``spaces`` defines ``name``.

    Args:
        spaces: The namespaces between ``Logurud`` and ``LoggerBase`` in
            the method resolution order of a class, from its marker.
        name: The name of a log method.

    Returns:
        Whether an override of that method comes before ``LoggerBase``.
    """
    return any(name in space for space in spaces)


def _steps_aside(method: _LogMethod) -> _LogMethod:
    """Make the log method ``method`` step aside for a later backend.

    Args:
        method: A classmethod of ``Logurud``, as ``wraps_classmethod``
            returns it.

    Returns:
        The same method as an ``_AsideMethod``, typed as it was given.
    """
    return typing.cast(_LogMethod, _AsideMethod(method))


def _level_name(level: object) -> int | str:
    """Return the level for `loguru` of the ``level`` of ``log``.

    `loguru` looks a level up among the ones it has seen before it checks
    the type: once level 20 has been logged it takes ``20.0`` as well, so
    the level is checked here. Only an ``int`` is looked up among the
    `logging` levels. An ``int`` or ``str`` subclass counts by the value
    it stores, and none of its methods is called.

    Args:
        level: The level that the caller passed.

    Returns:
        The name of a standard `logging` level, or the level as a plain
        ``int`` or ``str``.

    Raises:
        TypeError: When ``level`` is not an ``int`` or a ``str``. The
            message shows the level without running any code of it.
    """
    # The annotation is a promise of the caller, the check is for the
    # rest. A bool is an int here, as it is for `logging`, and `loguru`
    # takes the name of a level as well. The type of the value decides,
    # not the `__class__` that `isinstance` would ask the value for.
    # `Any` instead of casts, which would cost calls on every use.
    supplied: typing.Any = level
    kind: type = type(level)
    # A plain `int` or `str` first, the levels that almost every call has.
    if kind is int:
        plain: int = supplied
        return _LEVEL_NAMES.get(plain, plain)
    if kind is str:
        text: str = supplied
        return text
    if not issubclass(kind, (int, str)):
        raise TypeError(
            'level must be an int or a str, got '
            f'{type_name(supplied)}: {shown(supplied)}'
        )

    # A plain copy of the stored level, so neither the lookup below
    # nor `loguru` runs a method of an `int` or `str` subclass.
    # `int.__add__` and `str.__add__` read the stored value on PyPy
    # too, where `int.__int__` calls the subclass and `str.__str__`
    # gives a `str` with the length that the subclass reports.
    # A plain `int` or `str` was returned as it is above, without a copy.
    if issubclass(kind, int):
        number: int = int.__add__(supplied, 0)
        return _LEVEL_NAMES.get(number, number)

    return str.__add__(supplied, '')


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


def _translate_after_override(
    cls: typing.Any,
    method: str,
    level: tuple[object, ...],
    msg: object,
    args: tuple[object, ...],
    exc_info: typing.Any,
    extra: typing.Any,
    target: typing.Any,
    keywords: dict[str, typing.Any],
) -> tuple[int | str, ...] | None:
    """Translate a call that reached ``LoggerBase`` after an override.

    ``LoggerBase`` calls this, as ``Logurud._python_utils_translate``,
    for a class that logs through `loguru`,
    once an override between ``Logurud`` and ``LoggerBase`` has handed
    the call on (PR85-R14-LOGGER-COOPERATIVE). The rules are the ones
    of the ``Logurud`` method of the same name. A call that `loguru`
    takes as it is goes back to the ``LoggerBase`` method, which calls
    the logger itself, so a logger with ``opt(depth=1)`` names the
    override as in 4.2.2. Any other call is logged here, through
    ``_emit`` with ``_BOTTOM_DEPTH``.

    Args:
        cls: The class whose log method was called, a subclass of
            ``Logurud``.
        method: The name of the log method.
        level: The level of ``log`` as its only item, empty otherwise.
        msg: The message.
        args: The positional arguments for the message.
        exc_info: The ``exc_info`` of the call.
        extra: The ``extra`` of the call.
        target: The logger of the class, looked up first.
        keywords: What ``_log_kwargs`` returned, for `loguru`.

    Returns:
        The leading arguments for the logger method of the same name,
        the level for ``log`` and none otherwise, or ``None`` when the
        call was logged here.

    Raises:
        TypeError: When the level of ``log`` is not an ``int`` or a
            ``str``.
    """
    lead: tuple[int | str, ...] = (
        (_level_name(level[0]),) if method == 'log' else ()
    )
    pairs: list[tuple[str, object]] | None = (
        None if extra is None else _extra_pairs(extra)
    )
    name: _Method
    if method == 'exception':
        # With its default `exc_info` this is the `exception` of
        # `loguru`, as for `Logurud.exception`.
        if exc_info is True and _is_forwarded(msg, args, None, pairs):
            return lead
        name = 'error'
    else:
        if _is_forwarded(msg, args, exc_info, pairs):
            return lead
        name = typing.cast(_Method, method)

    cls._emit(
        target,
        name,
        lead,
        msg,
        args,
        exc_info,
        pairs,
        keywords,
        _BOTTOM_DEPTH,
    )
    return None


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

    if typing.TYPE_CHECKING:
        # Type checkers see the classmethod of 5.0.0, so an override as a
        # classmethod still type checks.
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
            """Return the keyword arguments for the `loguru` logger: none.

            Every log method passes what this returns to `loguru` as keyword
            arguments, which `loguru` formats the message with and adds to
            the ``extra`` of the record. A subclass can override it, as a
            classmethod or a staticmethod, to send keywords of its own, as
            in 4.2.2, and then every log method calls the override once,
            with the arguments of the call. The ``exc_info`` and ``extra``
            of the caller are translated by the log methods themselves, and
            `loguru` has no counterpart for ``stack_info`` and
            ``stacklevel``. The log method looks ``cls.logger`` up before it
            looks this up, as in 4.2.2, so an override that assigns another
            logger changes the next call.

            It is a staticmethod here, so a log method can tell from one
            lookup that a class does not override it, without the bound
            method that a classmethod makes, and then uses no keywords
            without the call, as this reads nothing and returns none.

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
        depth: int,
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
            depth: The frames between the `loguru` call here and the
                caller that the record should name: ``_DEPTH`` from a
                ``Logurud`` method, ``_BOTTOM_DEPTH`` from a ``LoggerBase``
                method after an override.

        Raises:
            TypeError: When ``args`` do not fit a ``%`` message and the
                record is emitted, or when a key of ``extra`` is the name
                of a parameter of ``bind``.
        """
        # The tail below is also in `_translated`: a fix to one goes to both.
        bind: collections.abc.Callable[..., loguru.Logger] | None = None
        values: dict[str, object] = {}
        if pairs:
            bind = _checked_bind(target, pairs)
            # The keys are plain `str`, so the `dict` hashes no code of the
            # caller, and a later entry of a key wins, as in `extra`. It is
            # built before the level is compared, so a comparison that runs
            # code of the caller cannot change what is bound.
            values = dict(pairs)

        # A record that `loguru` drops before it builds one needs no
        # `bind()` and no `opt()`, which cost more than the rest of the
        # call. The checks above still run, so the same errors are raised.
        if _rejected(
            target,
            level[0] if level else _METHOD_LEVELS[method],
            exc_info,
            keywords,
        ):
            return

        if bind is not None:
            target = bind(**values)

        exception: _ExcInfoType = exc_info or None
        if _is_loguru_message(msg, args):
            log: collections.abc.Callable[..., None] = getattr(
                target.opt(depth=depth, exception=exception), method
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

        lazy_log: collections.abc.Callable[..., None] = getattr(
            target.opt(depth=depth, exception=exception, lazy=True), method
        )
        # Only a plain empty `dict` skips the copy: any other value reaches
        # `items()` as in 5.0.0, which raises for a value that is no mapping.
        if type(keywords) is dict and not keywords:
            lazy_log(*level, '{}', render)
            return
        lazy: dict[str, collections.abc.Callable[[], object]] = {
            key: _as_is(value) for key, value in keywords.items()
        }
        lazy_log(*level, '{}', render, **lazy)

    #: The translation that ``LoggerBase`` asks for after an override. A
    #: plain function, so the lookup on the class does not bind it.
    _python_utils_translate = _translate_after_override

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.debug(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'DEBUG', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'debug',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.debug(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'DEBUG', exc_info, keywords)
                    or _translated(
                        target,
                        'debug',
                        (),
                        'DEBUG',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'DEBUG', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'debug',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.info(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'INFO', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'info',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.info(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'INFO', exc_info, keywords)
                    or _translated(
                        target,
                        'info',
                        (),
                        'INFO',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'INFO', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'info',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.warning(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'WARNING', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'warning',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.warning(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'WARNING', exc_info, keywords)
                    or _translated(
                        target,
                        'warning',
                        (),
                        'WARNING',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'WARNING', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'warning',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.error(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'ERROR', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'error',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.error(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'ERROR', exc_info, keywords)
                    or _translated(
                        target,
                        'error',
                        (),
                        'ERROR',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'ERROR', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'error',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.critical(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'CRITICAL', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'critical',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.critical(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'CRITICAL', exc_info, keywords)
                    or _translated(
                        target,
                        'critical',
                        (),
                        'CRITICAL',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'CRITICAL', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'critical',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        # The ``stacklevel`` that 4.2.2 passed on for `logging`, added up
        # where the call of `_log_kwargs` added it up, also when it is not
        # called.
        frames: int = stacklevel + _EXCEPTION_FRAMES
        # With its default `exc_info` this is the `exception` of `loguru`.
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is True
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.exception(msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, frames, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, 'ERROR', exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'error',
                    (),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is True
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.exception(msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, 'ERROR', exc_info, keywords)
                    or _translated(
                        target,
                        'error',
                        (),
                        'ERROR',
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, 'ERROR', exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'error',
                    (),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

    @_steps_aside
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
        # `_level_name` written out for a plain `int`, the level that almost
        # every call has. The annotation is a promise of the caller, the
        # type decides.
        supplied: object = level
        name: int | str = (
            _LEVEL_NAMES.get(level, level)
            if type(supplied) is int
            else _level_name(level)
        )

        target: loguru.Logger = cls.logger
        build: typing.Any = cls._log_kwargs
        if (
            not args
            and build is _LOG_KWARGS
            and exc_info is None
            and extra is None
        ):
            # The `_log_kwargs` of `Logurud` itself gives no keywords and
            # reads nothing, so a call that `loguru` takes as it is goes
            # there without the call, the dict and the `**`.
            target.log(name, msg)
            return
        keywords: dict[str, typing.Any] = (
            {}
            if build is _LOG_KWARGS
            else build(exc_info, stack_info, stacklevel, extra)
        )
        pairs: list[tuple[str, object]] | None
        entries: list[tuple[str, object]] | None
        if extra is None:
            pairs = None
        elif type(extra) is _DictType and (entries := _plain_entries(extra)):
            # A plain `dict` with entries is never forwarded. A call that
            # `loguru` drops makes only the checks that `_emit` made of it.
            emitter: typing.Any = cls._emit
            if (
                type(emitter) is _MethodType
                and emitter.__func__ is _EMIT
                and _dropped(target, name, exc_info, keywords)
            ):
                _checked_extra(target, entries)
            else:
                emitter(
                    target,
                    'log',
                    (name,),
                    msg,
                    args,
                    exc_info,
                    entries,
                    keywords,
                    _DEPTH,
                )
            return
        else:
            pairs = _extra_pairs(extra)
        # `_is_forwarded` written out, as this runs on every log call.
        text: typing.Any = msg
        if (
            exc_info is None
            and not pairs
            and (
                not args
                or (
                    '{' in text
                    if type(text) is str
                    else issubclass(type(text), str)
                    and str.__contains__(text, '{')
                )
            )
        ):
            target.log(name, msg, *args, **keywords)
        else:
            emit: typing.Any = cls._emit
            # A call without `extra` to a class without an `_emit` of
            # its own is dropped as before, or logged in one step.
            if (
                not pairs
                and type(emit) is _MethodType
                and emit.__func__ is _EMIT
                and (
                    _dropped(target, name, exc_info, keywords)
                    or _translated(
                        target,
                        'log',
                        (name,),
                        name,
                        msg,
                        args,
                        exc_info,
                        keywords,
                    )
                )
            ):
                return
            if (
                type(emit) is not _MethodType
                or emit.__func__ is not _EMIT
                or not _dropped(target, name, exc_info, keywords)
            ):
                # A call that `loguru` drops before it builds a record costs
                # no `_emit`, unless a subclass has an `_emit` of its own,
                # which gets every call as before. Every other call is
                # checked in `_emit`, as before.
                emit(
                    target,
                    'log',
                    (name,),
                    msg,
                    args,
                    exc_info,
                    pairs,
                    keywords,
                    _DEPTH,
                )
            elif pairs:
                # The check that `_emit` made before the level.
                _checked_bind(target, pairs)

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


#: The function of ``Logurud._emit``, so a log method can tell that a class
#: has no ``_emit`` of its own.
_EMIT: typing.Any = vars(Logurud)['_emit'].__func__
#: The function of ``Logurud._log_kwargs``. A log method whose class finds
#: exactly that function uses no keywords, without its call.
_LOG_KWARGS: typing.Any = vars(Logurud)['_log_kwargs'].__func__
