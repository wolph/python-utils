# mypy: disable-error-code=misc
"""Tests for the loguru mixin in ``python_utils.loguru``."""

import collections.abc
import contextlib
import copy
import decimal
import fractions
import functools
import inspect
import logging
import os
import re
import subprocess
import sys
import types
import typing
from unittest import mock

import loguru as loguru_lib
import pytest

from _python_utils_tests import colliding
from python_utils import (
    logger as logger_module,
    loguru,
)
from python_utils._class_logger import DefaultLogger, backend

pytest.importorskip('loguru')

#: Messages that ``str.format`` rejects or would rewrite.
BRACE_MESSAGES: tuple[str, ...] = (
    'payload {"spam": 1}',
    'set {1, 2}',
    'unbalanced {',
    'positional {}',
)


#: A message, its positional arguments and the text that is logged.
FORMAT_CASES: tuple[tuple[str, tuple[object, ...], str], ...] = (
    ('pct %s', (5,), 'pct 5'),
    ('%s and %s', ('spam', 'eggs'), 'spam and eggs'),
    ('%05.1f%%', (2.5,), '002.5%'),
    ('%(id)s', ({'id': 5},), '5'),
    ('%s', ({},), '{}'),
    ('%s', ({'id': 5},), "{'id': 5}"),
    ('%s', ((1, 2),), '(1, 2)'),
    ('{}', (5,), '5'),
    ('{} and {}', ('spam', 'eggs'), 'spam and eggs'),
    ('{} %s', (5,), '5 %s'),
    ('pct %s', (), 'pct %s'),
    ('100%', (), '100%'),
)


@pytest.fixture(autouse=True)
def shared_logger_is_left_alone() -> collections.abc.Iterator[None]:
    """Check that a test leaves the sinks of loguru as it found them.

    loguru has one logger for the whole process. A test that removes its
    sinks changes what every later test logs to, and loguru cannot put a
    removed sink back (PR4-08). The representation of the logger lists its
    sinks with their identifiers and levels.
    """
    before: str = repr(loguru_lib.logger)
    yield
    assert repr(loguru_lib.logger) == before


@pytest.fixture
def messages() -> collections.abc.Iterator[list[str]]:
    """Collect the text of every record loguru emits during a test."""
    collected: list[str] = []
    sink_id: int = loguru_lib.logger.add(collected.append, format='{message}')
    yield collected
    loguru_lib.logger.remove(sink_id)


def test_logurud() -> None:
    """Expose all loguru log-level methods on a subclass."""

    class MyClass(loguru.Logurud):
        pass

    my_class = MyClass()
    my_class.debug('debug')
    my_class.info('info')
    my_class.warning('warning')
    my_class.error('error')
    my_class.critical('critical')
    my_class.exception('exception')
    my_class.log(0, 'log')


def test_logurud_class_logs_before_first_instance(
    messages: list[str],
) -> None:
    """Log through the class methods before any instance exists."""

    class MyClass(loguru.Logurud):
        pass

    # Typed calls on the class and on an instance (R4-02): the checkers
    # run over this file, and a call they reject fails the type check.
    MyClass.info('spam')
    MyClass.log(logging.WARNING, 'eggs %s', 1, extra={'bacon': 1})
    MyClass().error('sausage')
    assert messages == ['spam\n', 'eggs 1\n', 'sausage\n']


def test_logurud_keeps_class_body_logger() -> None:
    """Keep a logger from the class body, also after the first instance."""
    custom: loguru_lib.Logger = loguru_lib.logger.bind(spam='eggs')

    class Parent(loguru.Logurud):
        logger = custom

    class Child(Parent):
        pass

    class Other(loguru.Logurud):
        pass

    Parent()
    Child()
    parent_logger: typing.Any = Parent.logger
    assert parent_logger is custom
    child_logger: typing.Any = Child.logger
    assert child_logger is custom
    other_logger: typing.Any = Other.logger
    assert other_logger is not custom
    made: typing.Any = Other()
    other_logger = Other.logger
    made_logger: typing.Any = made.logger
    assert other_logger is made_logger


@pytest.mark.parametrize('message', BRACE_MESSAGES)
def test_logurud_message_with_braces(
    messages: list[str], message: str
) -> None:
    """Log a message that contains braces exactly as it was given."""

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    my_class.info(message)
    assert messages == [f'{message}\n']


def test_logurud_braces_in_every_method(messages: list[str]) -> None:
    """Accept a message with braces in every log-level method."""

    class MyClass(loguru.Logurud):
        pass

    message: str = 'payload {"spam": 1}'
    my_class: loguru.Logurud = MyClass()
    my_class.debug(message)
    my_class.info(message)
    my_class.warning(message)
    my_class.error(message)
    my_class.critical(message)
    my_class.exception(message)
    my_class.log(20, message)
    assert len(messages) == 7
    assert all(logged.startswith(message) for logged in messages)


@pytest.fixture
def records() -> collections.abc.Iterator[list[typing.Any]]:
    """Collect the record of every message loguru emits during a test."""
    collected: list[typing.Any] = []
    sink_id: int = loguru_lib.logger.add(
        lambda message: collected.append(message.record),
        format='{message}',
        level=0,
    )
    yield collected
    loguru_lib.logger.remove(sink_id)


def test_logurud_keeps_explicit_extra(records: list[typing.Any]) -> None:
    """Bind an explicit ``extra`` to the loguru record, key by key."""

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    my_class.info('spam')
    my_class.info('spam', extra={'eggs': 1})
    my_class.info('spam', extra={})
    my_class.info('spam')

    assert [dict(record['extra']) for record in records] == [
        {},
        {'eggs': 1},
        {},
        {},
    ]


def test_logurud_extra_adds_to_bound_values(records: list[typing.Any]) -> None:
    """Keep what a logger from the class body has bound itself."""

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.bind(spam='spam')

    MyClass().info('bacon', extra={'eggs': 1})
    assert dict(records[0]['extra']) == {'spam': 'spam', 'eggs': 1}


#: The named parameters of ``loguru.Logger.bind``, which ``bind(**extra)``
#: cannot take as keys.
BIND_CODE: types.CodeType = type(loguru_lib.logger).bind.__code__
BIND_PARAMETERS: tuple[str, ...] = BIND_CODE.co_varnames[
    : BIND_CODE.co_argcount + BIND_CODE.co_kwonlyargcount
]


class UnshowableKey(str):
    """A key whose ``repr`` raises."""

    __slots__ = ()

    def __repr__(self) -> str:
        """Fail as a ``__repr__`` of its own can."""
        raise RuntimeError('no repr')


def test_logurud_extra_key_of_bind_that_cannot_be_shown(
    records: list[typing.Any],
) -> None:
    """Raise the ``TypeError`` for a key of ``bind`` without a text.

    The message holds the ``repr`` of the key, so a ``str`` subclass with
    the name of the parameter of ``bind`` and a ``__repr__`` that raises
    raised the error of its ``__repr__`` instead (PR4-R7-05). The key is
    written by ``str`` itself now, which never calls the ``__repr__`` of
    the subclass (R9-ERROR-01).
    """

    class MyClass(loguru.Logurud):
        pass

    key: str = UnshowableKey(BIND_PARAMETERS[0])
    with pytest.raises(TypeError) as caught:
        MyClass.info('x', extra={key: 1})

    assert str(caught.value) == (
        f'extra key {BIND_PARAMETERS[0]!r} is the name of a '
        'parameter of the loguru bind method and cannot be bound'
    )
    assert records == []


@pytest.mark.parametrize('key', ['__self', 'self', 'kwargs'])
def test_logurud_extra_binds_keys_like_the_parameters_of_bind(
    records: list[typing.Any], key: str
) -> None:
    """Bind a key that only looks like a parameter of ``bind``.

    The first parameter of ``bind`` is ``_Logger__self`` after name
    mangling, so these keys are ordinary keyword arguments. They are bound
    like every other key, and the patchers of a logger from the class body
    see them. A later call without the key does not have it.
    """
    patched: list[dict[str, object]] = []

    class MyClass(loguru.Logurud):
        pass

    class Body(loguru.Logurud):
        logger = (
            loguru_lib.logger.opt(depth=1)
            .bind(spam='eggs')
            .patch(lambda record: patched.append(dict(record['extra'])))
        )

    MyClass().info('x', extra={key: 1})
    MyClass.info('%s', 'x', extra={key: 2})
    Body().info('x', extra={key: 3, 'bacon': 4})
    Body.exception('x', extra={key: 5})
    MyClass().info('x')

    assert [dict(record['extra']) for record in records] == [
        {key: 1},
        {key: 2},
        {'spam': 'eggs', key: 3, 'bacon': 4},
        {'spam': 'eggs', key: 5},
        {},
    ]
    assert patched == [
        {'spam': 'eggs', key: 3, 'bacon': 4},
        {'spam': 'eggs', key: 5},
    ]


@pytest.mark.parametrize('key', BIND_PARAMETERS)
def test_logurud_extra_rejects_the_parameter_names_of_bind(
    records: list[typing.Any], key: str
) -> None:
    """Reject an ``extra`` key that ``bind`` cannot take (PR4-R4-02).

    ``bind(**extra)`` cannot take the name of a parameter of ``bind``
    itself, ``_Logger__self``, and no public loguru API puts a value into
    the record before the patchers of the core and of a logger from the
    class body run. Such a key would pass a patcher that redacts the extra
    values, so it raises ``TypeError`` naming the key, in every method and
    call shape, before anything is logged.
    """
    patched: list[dict[str, object]] = []

    class MyClass(loguru.Logurud):
        pass

    class Body(loguru.Logurud):
        logger = (
            loguru_lib.logger.opt(depth=1)
            .bind(spam='eggs')
            .patch(lambda record: patched.append(dict(record['extra'])))
        )

    calls: list[collections.abc.Callable[[], None]] = [
        lambda: MyClass().info('x', extra={key: 1}),
        lambda: MyClass.info('%s', 'x', extra={key: 2}),
        lambda: MyClass.debug('{', extra={key: 3, 'bacon': 4}),
        lambda: MyClass.log(logging.WARNING, 'x', extra={key: 5}),
        lambda: MyClass().exception('x', extra={key: 6}),
        lambda: Body().info('x', extra={key: 7, 'bacon': 8}),
        lambda: Body.exception('x', extra={key: 9}),
    ]
    for call in calls:
        with pytest.raises(TypeError, match=f'extra key {key!r} '):
            call()

    assert records == []
    assert patched == []


def redactor_scenario() -> None:
    """Log extra values through patchers that clear or redact all of them.

    The patcher of the core, set with ``configure``, cannot be removed
    again, so this runs in a process of its own.
    """
    seen: list[dict[str, object]] = []
    loguru_lib.logger.remove()
    loguru_lib.logger.add(
        lambda message: seen.append(dict(message.record['extra'])),
        level=0,
    )
    reserved: str = BIND_PARAMETERS[0]

    def redact(record: typing.Any) -> None:
        """Replace every extra value of the record."""
        for name in record['extra']:
            record['extra'][name] = 'redacted'

    class Assigned(loguru.Logurud):
        logger = loguru_lib.logger.opt(depth=1).patch(redact)

    class Plain(loguru.Logurud):
        pass

    Assigned.info('x', extra={'a': 1})
    with pytest.raises(TypeError, match=f'extra key {reserved!r} '):
        Assigned.info('x', extra={reserved: 1})

    loguru_lib.logger.configure(patcher=lambda record: record['extra'].clear())
    Plain.info('x', extra={'a': 1})
    Plain.info('%s', 'x', extra={'a': 1})
    with pytest.raises(TypeError, match=f'extra key {reserved!r} '):
        Plain.info('x', extra={reserved: 1})

    assert seen == [{'a': 'redacted'}, {}, {}]


def test_logurud_extra_passes_through_redacting_patchers() -> None:
    """Let a redacting patcher see every value of ``extra`` (PR4-R4-02).

    The values are bound, so a patcher of the core and a patcher of a
    logger from the class body run over them. No caller value reaches the
    sink past them.
    """
    run_alone('redactor_scenario')


#: The arguments of every ``_log_kwargs`` call of an overriding class.
KwargsCall: typing.TypeAlias = tuple[
    object, bool, int, collections.abc.Mapping[str, object] | None
]


def tenant() -> str:
    """A keyword value that a lazy loguru call would call."""
    return 'called'


class Tenant(loguru.Logurud):
    """A class that sends a keyword of its own to loguru, as in 4.2.2."""

    calls: typing.ClassVar[list[KwargsCall]] = []

    @classmethod
    def _log_kwargs(
        cls,
        exc_info: typing.Any,
        stack_info: bool,
        stacklevel: int,
        extra: collections.abc.Mapping[str, object] | None,
    ) -> dict[str, typing.Any]:
        """Note the arguments and return the keyword of the tenant."""
        cls.calls.append((exc_info, stack_info, stacklevel, extra))
        return {'tenant': 'a', 'source': tenant}


class TenantOnTop(loguru.Logurud):
    """A class that adds its keyword to the one of its parent."""

    @classmethod
    def _log_kwargs(
        cls,
        exc_info: typing.Any,
        stack_info: bool,
        stacklevel: int,
        extra: collections.abc.Mapping[str, object] | None,
    ) -> dict[str, typing.Any]:
        """Return the keywords of the parent and the tenant."""
        keywords: dict[str, typing.Any] = super()._log_kwargs(
            exc_info, stack_info, stacklevel, extra
        )
        return {**keywords, 'tenant': 'a'}


#: The extra that the keywords of ``Tenant`` give a record.
TENANT: dict[str, object] = {'tenant': 'a', 'source': tenant}


def test_logurud_passes_the_keywords_of_an_override(
    records: list[typing.Any],
) -> None:
    """Hand the keywords of a ``_log_kwargs`` override on (PR4-R4-05).

    In 4.2.2 every log method passed what ``_log_kwargs`` returned to
    loguru, which adds keyword arguments to the extra of the record. An
    override is called once per call with the arguments of 4.2.2, and
    its keywords reach loguru for an ordinary call and for a translated
    one. The caller's ``exc_info`` and ``extra`` are still translated, and
    a callable keyword value is not called on the lazy ``%`` path.
    """
    Tenant.calls.clear()
    Tenant().info('ready')
    Tenant.debug('ready')
    Tenant.warning('{} ready', 1)
    Tenant.error('ready')
    Tenant.critical('ready')
    Tenant.log(logging.INFO, 'ready')
    try:
        int('eggs')
    except ValueError:
        Tenant.exception('ready')
        Tenant.info('pct %s', 5, exc_info=True)

    Tenant.info('x', extra={'b': 1}, stack_info=True, stacklevel=3)
    Tenant.log(logging.WARNING, '%s', Text('spam'))
    Tenant.exception('x', exc_info=False)

    assert [
        (record['message'], dict(record['extra'])) for record in records
    ] == [
        ('ready', TENANT),
        ('ready', TENANT),
        ('1 ready', TENANT),
        ('ready', TENANT),
        ('ready', TENANT),
        ('ready', TENANT),
        ('ready', TENANT),
        ('pct 5', TENANT),
        ('x', {'b': 1, **TENANT}),
        ('spam', TENANT),
        ('x', TENANT),
    ]
    assert [record['level'].name for record in records] == [
        'INFO',
        'DEBUG',
        'WARNING',
        'ERROR',
        'CRITICAL',
        'INFO',
        'ERROR',
        'INFO',
        'INFO',
        'WARNING',
        'ERROR',
    ]
    assert [bool(record['exception']) for record in records] == [
        *[False] * 6,
        True,
        True,
        False,
        False,
        False,
    ]
    exception_frames: int = int(sys.version_info < (3, 11))
    assert Tenant.calls == [
        (None, False, 1, None),
        (None, False, 1, None),
        (None, False, 1, None),
        (None, False, 1, None),
        (None, False, 1, None),
        (None, False, 1, None),
        (True, False, 1 + exception_frames, None),
        (True, False, 1, None),
        (None, True, 3, {'b': 1}),
        (None, False, 1, None),
        (False, False, 1 + exception_frames, None),
    ]


def test_logurud_keywords_on_top_of_the_parent(
    records: list[typing.Any],
) -> None:
    """Give an override that extends its parent only its own keywords.

    In 4.2.2 the ``_log_kwargs`` of ``Logurud`` returned no keyword
    without an ``extra``, so an override that adds to it sent only the
    tenant to loguru. That parent returns no keyword at all now, because
    the caller's ``extra`` is bound flat (PR4-R4-05).
    """
    TenantOnTop().info('ready')
    TenantOnTop.info('pct %s', 5, extra={'b': 1})
    assert [
        (record['message'], dict(record['extra'])) for record in records
    ] == [('ready', {'tenant': 'a'}), ('pct 5', {'b': 1, 'tenant': 'a'})]


def test_logurud_keywords_of_an_override_format_the_message(
    records: list[typing.Any],
) -> None:
    """Let loguru format a brace message with override keywords, as 4.2.2.

    loguru runs ``str.format`` over a message that comes with keyword
    arguments, so an unbalanced brace raises its error, and a field that
    names a keyword is filled in.
    """
    with pytest.raises(ValueError):
        Tenant.info('{')

    Tenant.info('for {tenant}')
    assert [record['message'] for record in records] == ['for a']


def test_logurud_override_calls_the_function_of_log_kwargs(
    records: list[typing.Any],
) -> None:
    """Let an override call ``Logurud._log_kwargs.__func__``, as 5.0.0.

    As a staticmethod it had no ``__func__``, so every log call of such a
    class raised ``AttributeError``.
    """

    class Tagged(loguru.Logurud):
        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]:
            """Send the keywords of ``Logurud`` with a tag of ``cls``."""
            parent: typing.Any = loguru.Logurud._log_kwargs
            keywords: dict[str, typing.Any] = parent.__func__(
                cls, exc_info, stack_info, stacklevel, extra
            )
            keywords['tag'] = cls.__name__
            return keywords

    Tagged.info('ready')
    Tagged.warning('%s ready', 'all')
    Tagged.log(logging.INFO, 'ready')
    try:
        int('eggs')
    except ValueError:
        Tagged.exception('ready')

    assert [record['extra']['tag'] for record in records] == ['Tagged'] * 4
    assert [record['message'] for record in records] == [
        'ready',
        'all ready',
        'ready',
        'ready',
    ]


def test_logurud_logs_on_the_logger_from_before_the_override(
    records: list[typing.Any],
) -> None:
    """Log on the logger that the class had when the call began (PR4-R7-04).

    In 4.2.2 every log method looked ``cls.logger`` up before it called
    ``_log_kwargs``, so an override that assigns another logger changes
    the logger of the next call. The log methods of ``Logurud`` called the
    override first and logged the current record on the new logger, on
    the forwarded path and on the translated one.
    """

    class Rerouted(loguru.Logurud):
        logger = loguru_lib.logger.bind(route=0)
        routes: typing.ClassVar[int] = 0

        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]:
            """Assign the logger for the next call."""
            cls.routes += 1
            cls.logger = loguru_lib.logger.bind(route=cls.routes)
            return {}

    Rerouted.info('ready')
    Rerouted.info('%s ready', 'all')
    Rerouted.debug('ready')
    Rerouted.warning('ready', extra={'x': 1})
    Rerouted.error('ready')
    Rerouted.critical('ready', exc_info=False)
    Rerouted.log(logging.INFO, 'ready')
    Rerouted.log(logging.INFO, '%d ready', 1)
    try:
        int('eggs')
    except ValueError:
        Rerouted.exception('ready')
        Rerouted.exception('%s ready', 'all')

    assert [record['extra']['route'] for record in records] == list(range(10))
    assert Rerouted.routes == 10


class LoguruPerClass:
    """A descriptor that gives every class a loguru logger bound to it."""

    def __get__(self, instance: object, owner: type) -> typing.Any:
        """Return the logger of ``owner``."""
        return loguru_lib.logger.bind(owner=owner.__name__)


def test_logurud_logger_of_a_mixin_after_it(
    records: list[typing.Any],
) -> None:
    """Use the logger of a mixin that comes after ``Logurud`` (PR4-R7-01).

    The default lookup of ``Logurud`` comes before such a mixin in the
    method resolution order, so it gave the default logger where 4.2.2
    found the logger of the mixin, before the first instance at least.
    The mixin's logger wins before and after the first instance, and a
    descriptor there is bound to the class that is asked.
    """
    custom: typing.Any = loguru_lib.logger.bind(route='mixin')

    class Configured:
        logger: typing.Any = custom

    class Child(loguru.Logurud, Configured):
        pass

    class PerClass:
        logger: typing.Any = LoguruPerClass()

    class Other(loguru.Logurud, PerClass):
        pass

    child: typing.Any = Child
    other: typing.Any = Other
    child_logger: typing.Any = child.logger
    assert child_logger is custom
    child.info('before')
    child().info('after')
    other.info('ready')
    other().info('ready')
    assert [dict(record['extra']) for record in records] == [
        {'route': 'mixin'},
        {'route': 'mixin'},
        {'owner': 'Other'},
        {'owner': 'Other'},
    ]
    assert '_python_utils_logger' not in vars(Child)
    del Configured.logger
    child_logger = child.logger
    assert child_logger is not custom


class LevelKeyword(loguru.Logurud):
    """A class whose keyword has the name of the level parameter of loguru.

    ``Logger.log`` of loguru takes the level as ``_Logger__level`` after
    name mangling, and the severity methods such as ``Logger.info`` have
    no such parameter, so 4.2.2 logged ``info('ready')`` with this keyword.
    """

    @classmethod
    def _log_kwargs(
        cls,
        exc_info: typing.Any,
        stack_info: bool,
        stacklevel: int,
        extra: collections.abc.Mapping[str, object] | None,
    ) -> dict[str, typing.Any]:
        """Return the keyword with the name of the level parameter."""
        return {'_Logger__level': 'tenant'}


def test_logurud_translated_call_with_the_keyword_of_a_level(
    records: list[typing.Any],
) -> None:
    """Translate a severity call through its own loguru method.

    A call with ``exc_info``, ``extra`` or ``%`` arguments went to the
    generic ``Logger.log`` of loguru, whose level parameter collided with
    the keyword of the override, so the call raised ``TypeError`` where
    ``info('ready')`` logged (S16, review PR4-R6-05). Each severity
    method now uses its own loguru method, and ``exception`` uses
    ``error``.
    """
    LevelKeyword.info('ready')
    LevelKeyword.info('ready', exc_info=False)
    LevelKeyword.info('ready', extra={'x': 1})
    LevelKeyword.debug('%s ready', 'all')
    LevelKeyword.warning('{} ready', 'all', exc_info=False)
    LevelKeyword.error('ready', extra={'x': 1})
    LevelKeyword.critical('%d ready', 1)
    try:
        int('eggs')
    except ValueError:
        LevelKeyword.exception('ready', extra={'x': 1})
        LevelKeyword.exception('%s ready', 'all')

    assert [
        (record['level'].name, record['message']) for record in records
    ] == [
        ('INFO', 'ready'),
        ('INFO', 'ready'),
        ('INFO', 'ready'),
        ('DEBUG', 'all ready'),
        ('WARNING', 'all ready'),
        ('ERROR', 'ready'),
        ('CRITICAL', '1 ready'),
        ('ERROR', 'ready'),
        ('ERROR', 'all ready'),
    ]
    assert [record['extra']['_Logger__level'] for record in records] == [
        'tenant'
    ] * 9
    assert [record['exception'] is not None for record in records] == [
        False
    ] * 7 + [True, True]


def test_logurud_keywords_of_an_override_format_a_message_object(
    records: list[typing.Any],
) -> None:
    """Format a message object with the keywords of an override as well.

    A message object with positional arguments is formatted by the log
    method, and its brace branch had the positional arguments only, so
    ``'{tenant} {}'`` raised ``KeyError`` where the same string logged
    ``'a 1'`` (S16, review PR4-R5-03). The keywords also reach the extra.
    """
    Tenant.calls.clear()
    Tenant.info(Text('{tenant} {}'), 1)
    Tenant.info(Text('{} {tenant}'), 1, extra={'x': 2})
    Tenant.log(logging.INFO, Text('{tenant} {0}'), 1, exc_info=False)
    Tenant.info(Text('{source.__name__} {}'), 1)
    Tenant.info('{tenant} {}', 1)
    assert [record['message'] for record in records] == [
        'a 1',
        '1 a',
        'a 1',
        'tenant 1',
        'a 1',
    ]
    assert [dict(record['extra']) for record in records] == [
        TENANT,
        {'x': 2, **TENANT},
        TENANT,
        TENANT,
        TENANT,
    ]
    assert len(Tenant.calls) == 5

    with pytest.raises(KeyError):
        Tenant.info(Text('{other} {}'), 1)


@pytest.mark.parametrize(
    'message', ['{', 'brace {x} extra', 'payload {"spam": 1}', '100%']
)
def test_logurud_extra_leaves_the_message_alone(
    records: list[typing.Any], message: str
) -> None:
    """Log a message as written when only an ``extra`` comes with it."""

    class MyClass(loguru.Logurud):
        pass

    MyClass().info(message, extra={'a': 1})
    assert records[0]['message'] == message
    assert dict(records[0]['extra']) == {'a': 1}


@pytest.mark.parametrize(('message', 'args', 'expected'), FORMAT_CASES)
def test_logurud_formats_positional_arguments(
    records: list[typing.Any],
    message: str,
    args: tuple[object, ...],
    expected: str,
) -> None:
    """Format positional arguments as ``logging`` or as loguru would.

    A message with a brace is a loguru message and is formatted with
    ``str.format``. Any other message that comes with arguments is a
    ``logging`` message and is formatted with ``%``, where a single
    non-empty mapping is the operand itself. A call without positional
    arguments is logged as written.
    """

    class MyClass(loguru.Logurud):
        pass

    MyClass().info(message, *args)
    assert records[0]['message'] == expected


def test_logurud_formats_a_message_that_is_not_a_string(
    records: list[typing.Any],
) -> None:
    """Format the text of a message object, as ``logging`` does."""

    class Template:
        def __str__(self) -> str:
            """Return a ``%`` template."""
            return 'spam %s'

    class MyClass(loguru.Logurud):
        pass

    MyClass().info(Template(), 'eggs')
    MyClass().info(Template())
    assert [record['message'] for record in records] == [
        'spam eggs',
        'spam %s',
    ]


def _spam_template(self: object) -> str:
    """Return a ``%`` template."""
    return 'spam %s'


#: A message class whose objects claim ``str`` as their ``__class__``.
_ClaimsStr: type = type(
    '_ClaimsStr', (), {'__class__': str, '__str__': _spam_template}
)


class _HookedMessage(str):
    """A ``str`` message whose ``in`` lies and is recorded."""

    calls: typing.ClassVar[list[str]] = []

    def __contains__(self, item: object) -> bool:
        _HookedMessage.calls.append('contains')
        return False


def test_logurud_message_kind_by_its_type(
    records: list[typing.Any],
) -> None:
    """Choose the format of a message by its type and text (PR4-R9-6).

    An object that claims ``str`` as its ``__class__`` is a message object,
    formatted from its ``str()``. 4.2.2 forwarded it to `loguru`, which
    raised ``ValueError``, and the check for a ``{`` then raised the
    ``TypeError`` of ``in`` for it. A ``str`` subclass is looked at by its
    stored text, without its ``__contains__``.
    """

    class MyClass(loguru.Logurud):
        pass

    message: typing.Any = _ClaimsStr()
    assert isinstance(message, str)
    _HookedMessage.calls.clear()
    MyClass.info(message, 'eggs')
    MyClass.info(_HookedMessage('{} and {}'), 'spam', 'eggs')
    MyClass.info(_HookedMessage('{} and {}'), 'spam', 'eggs', extra={'a': 1})
    assert [record['message'] for record in records] == [
        'spam eggs',
        'spam and eggs',
        'spam and eggs',
    ]
    assert _HookedMessage.calls == []


@pytest.mark.parametrize(
    ('message', 'args'),
    [
        ('spam', (5,)),
        ('%s %s', (5,)),
        ('%d', ('eggs',)),
    ],
)
def test_logurud_reports_a_percent_mismatch(
    records: list[typing.Any], message: str, args: tuple[object, ...]
) -> None:
    """Raise the error of the ``%`` operator for arguments that do not fit.

    The record is formatted when a sink takes it, so there has to be one.
    """

    class MyClass(loguru.Logurud):
        pass

    with pytest.raises(TypeError):
        _: str = message % args

    with pytest.raises(TypeError):
        MyClass().info(message, *args)


class Explosive:
    """An object that cannot be turned into text."""

    def __str__(self) -> str:
        """Fail, as an object with a broken ``__str__`` does."""
        raise RuntimeError('converted to a string')


class Stateful:
    """A message whose text changes with every conversion.

    Attributes:
        texts: The texts that the conversions return, in order.
        conversions: How many times the message was converted.
    """

    def __init__(self, *texts: str) -> None:
        """Store the texts to hand out."""
        self.texts: tuple[str, ...] = texts
        self.conversions: int = 0

    def __str__(self) -> str:
        """Return the next text."""
        self.conversions += 1
        return self.texts[self.conversions - 1]


def run_alone(scenario: str) -> None:
    """Run a scenario function of this module in a process of its own.

    A scenario replaces the sinks of loguru, which cannot be undone, so it
    gets a logger that no other test shares (PR4-08). Its assertions run
    in the child, and a failure comes back with the traceback.

    Args:
        scenario: The name of a function in this module without arguments.
    """
    environment: dict[str, str] = dict(os.environ)
    environment['PYTHONPATH'] = os.pathsep.join(sys.path)
    program: str = f'import {__name__} as module; module.{scenario}()'
    child: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, '-c', program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert child.returncode == 0, child.stderr


def filtered_call_scenario() -> None:
    """Log below the level of the only sink, which starts at ``INFO``."""
    collected: list[str] = []
    loguru_lib.logger.remove()
    loguru_lib.logger.add(collected.append, format='{message}', level='INFO')

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    message: Stateful = Stateful('spam %s')
    my_class.debug('%s', Explosive())
    my_class.debug('{}', Explosive())
    my_class.debug(Explosive())
    my_class.debug(Explosive(), 'eggs')
    my_class.debug(message, 'eggs')
    my_class.debug('spam', 5)
    my_class.log(logging.DEBUG, '%s', Explosive())
    my_class.debug(Explosive(), extra={'bacon': 1})
    assert message.conversions == 0
    assert collected == []

    with pytest.raises(RuntimeError, match='converted to a string'):
        my_class.info('%s', Explosive())

    with pytest.raises(RuntimeError, match='converted to a string'):
        my_class.info(Explosive(), 'eggs')

    with pytest.raises(RuntimeError, match='converted to a string'):
        my_class.info(Explosive())

    my_class.info(message, 'eggs')
    assert collected == ['spam eggs\n']


def test_logurud_leaves_a_filtered_call_alone() -> None:
    """Convert nothing for a record that no sink takes (R4-03).

    ``logging`` formats a record after its level check, and loguru formats
    after its own. A ``debug`` call below every sink must not call
    ``__str__`` on the message or on an argument, which can be slow or
    can raise.
    """
    run_alone('filtered_call_scenario')


def disabled_module_scenario() -> None:
    """Log from a module that loguru has disabled, and enable it again."""
    collected: list[str] = []
    loguru_lib.logger.remove()
    loguru_lib.logger.add(collected.append, format='{message}', level=0)

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    message: Stateful = Stateful('spam %s')
    loguru_lib.logger.disable(__name__)
    my_class.error('%s', Explosive())
    my_class.error(Explosive(), 'eggs')
    my_class.error(Explosive())
    my_class.error(message, 'eggs')
    my_class.error('spam', 5)
    assert message.conversions == 0
    assert collected == []

    loguru_lib.logger.enable(__name__)
    my_class.error(message, 'eggs')
    assert collected == ['spam eggs\n']


def test_logurud_leaves_a_disabled_module_alone() -> None:
    """Convert nothing for a module that loguru has disabled (R4-03)."""
    run_alone('disabled_module_scenario')


def _independent_logger() -> typing.Any:
    """Return a loguru logger with a core of its own and no sink.

    The shared core keeps its sinks, and a sink added to this logger
    reaches only the records of this logger.
    """
    shared: typing.Any = loguru_lib.logger
    independent: typing.Any = copy.copy(shared)
    core: typing.Any = shared._core
    independent._core = core.__class__()
    return independent


def test_logurud_translates_nothing_for_a_record_that_loguru_drops() -> None:
    """Skip ``bind`` and ``opt`` for a record that loguru drops unseen.

    Without a sink, or below the level of every sink, loguru returns
    before it looks at the record. The checks of the log method still run
    and raise as before, and a level that loguru has not seen yet is left
    to loguru, which logs it.
    """
    independent: typing.Any = _independent_logger()

    class MyClass(loguru.Logurud):
        logger = independent.opt(depth=1)

    my_class: typing.Any = MyClass
    my_class.info('%s', Explosive())
    my_class.info('spam', extra={'eggs': Explosive()})
    my_class.error('spam', exc_info=True)
    my_class.log(33, '%s', Explosive())
    with pytest.raises(TypeError, match='_Logger__self'):
        my_class.info('spam %s', 1, extra={BIND_PARAMETERS[0]: 1})
    with pytest.raises(TypeError, match='extra must be a mapping'):
        my_class.info('spam %s', 1, extra=[])
    with pytest.raises(TypeError, match='level must be an int or a str'):
        my_class.log(20.0, 'spam %s', 1)

    collected: list[str] = []
    independent.add(collected.append, format='{level} {message}', level=20)
    my_class.debug('%s', Explosive())
    my_class.debug('spam', extra={'eggs': 1})
    my_class.log(37, 'spam %s', 'eggs')
    my_class.log(37, 'spam %s', 'ham')
    my_class.info('spam %s', 'eggs', extra={'eggs': 1})
    assert collected == [
        'Level 37 spam eggs\n',
        'Level 37 spam ham\n',
        'INFO spam eggs\n',
    ]


@contextlib.contextmanager
def calls_of(
    *functions: types.FunctionType,
) -> collections.abc.Generator[list[str], None, None]:
    """Collect the names of ``functions`` as they are called, in order.

    A profile function watches the calls, so the functions themselves stay
    as they are and their code objects are those that loguru runs.
    """
    codes: dict[types.CodeType, str] = {
        function.__code__: function.__name__ for function in functions
    }
    names: list[str] = []

    def profile(frame: types.FrameType, event: str, arg: object) -> None:
        """Note a call of one of the watched functions."""
        if event == 'call' and frame.f_code in codes:
            names.append(codes[frame.f_code])

    previous: typing.Any = sys.getprofile()
    sys.setprofile(profile)
    try:
        yield names
    finally:
        sys.setprofile(previous)


def drops_early_scenario() -> None:
    """Watch ``bind`` and ``opt`` of loguru for calls that it drops.

    The profile function of ``calls_of`` replaces the profiler of the
    process, so this runs in a process of its own (PR85-R17-PROFILER-RESTORE).
    """
    my_class, tagged, logger_class = early_drop_classes()
    with calls_of(logger_class.bind, logger_class.opt) as dropped:
        early_drops(my_class)
    assert dropped == []

    with calls_of(logger_class.bind, logger_class.opt) as delegated:
        full_calls(my_class, tagged)
    assert delegated == ['opt', 'opt']


def early_drop_classes() -> tuple[typing.Any, typing.Any, typing.Any]:
    """Return two classes on a logger without a sink, and its class.

    The second has a ``_log_kwargs`` that sends a keyword with the name of
    the message parameter of loguru.
    """
    independent: typing.Any = _independent_logger()
    logger_class: typing.Any = type(loguru_lib.logger)
    message_name: str = logger_class.info.__code__.co_varnames[1]

    class MyClass(loguru.Logurud):
        logger = independent.opt(depth=1)

    class Tagged(MyClass):
        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]:
            """Send a keyword with the name of the message parameter."""
            return {message_name: 'tag'}

    return MyClass, Tagged, logger_class


def early_drops(my_class: typing.Any) -> None:
    """Make the calls that loguru drops before it looks at them."""
    my_class.info('%s', Explosive())
    my_class.info('spam %s', 1, extra={'eggs': Explosive()})
    my_class.error('spam %s', 1, exc_info=True)
    my_class.error('spam %s', 1, exc_info=(None, None, None))


@pytest.mark.parametrize(
    ('name', 'level'),
    [
        ('debug', 'DEBUG'),
        ('info', 'INFO'),
        ('warning', 'WARNING'),
        ('error', 'ERROR'),
        ('critical', 'CRITICAL'),
        ('exception', 'ERROR'),
    ],
)
def test_logurud_every_method_drops_a_translated_call(
    name: str, level: str
) -> None:
    """Drop a ``%`` call of every log method that loguru drops unseen.

    Each log method checks for such a record itself before it hands a
    translated call on, so the message is never converted. With a sink
    the same call is formatted and logged.
    """
    independent: typing.Any = _independent_logger()

    class MyClass(loguru.Logurud):
        logger = independent.opt(depth=1)

    method: typing.Any = getattr(MyClass, name)
    method('%s', Explosive())

    collected: list[str] = []
    independent.add(collected.append, format='{level} {message}', level=0)
    method('%s', 'spam')
    # `exception` adds a traceback line, which is not what is tested.
    first_lines: list[str] = [text.partition('\n')[0] for text in collected]
    assert first_lines == [f'{level} spam']


def test_logurud_compares_a_severity_once_before_loguru() -> None:
    """Compare the severity of a translated call once before `loguru` does.

    `loguru` stores the severity of a level as it was given, which can be
    an ``int`` subclass with a ``__lt__`` of its own. The check for a
    record that `loguru` would drop runs once for a call, with ``extra``
    or without, so that ``__lt__`` runs as often and in the same order as
    in 5.0 before the message is formatted.
    """
    events: list[str] = []

    class Severity(int):
        def __lt__(self, other: object) -> bool:
            events.append('lt')
            return int.__lt__(self, typing.cast(int, other))

    class Message:
        def __str__(self) -> str:
            events.append('str')
            return 'spam'

    independent: typing.Any = _independent_logger()
    independent.level('PYTHON_UTILS_SEVERITY', no=Severity(25))

    class MyClass(loguru.Logurud):
        logger = independent.opt(depth=1)

    # The level is a name that `loguru` knows, which `log` takes as well.
    my_class: typing.Any = MyClass
    collected: list[str] = []
    independent.add(collected.append, format='{level} {message}', level=0)
    # `loguru` compares the severity when it registers the level.
    for extra in [None, {'eggs': 'bacon'}]:
        events.clear()
        my_class.log('PYTHON_UTILS_SEVERITY', '%s', Message(), extra=extra)
        # One comparison here, then the one of `loguru` before it formats.
        assert events[: events.index('str') + 1] == ['lt', 'lt', 'str']

    assert collected == ['PYTHON_UTILS_SEVERITY spam\n'] * 2


def full_calls(my_class: typing.Any, tagged: typing.Any) -> None:
    """Make the calls that go the full way to loguru."""
    my_class.error('spam %s', 1, exc_info=ValueError('eggs'))
    with pytest.raises(TypeError, match='multiple values'):
        tagged.info('value: %s', 1)


def test_logurud_drops_early_only_what_cannot_differ() -> None:
    """Skip ``bind`` and ``opt`` only for a call that nothing can change.

    A call with keywords of ``_log_kwargs`` or an ``exc_info`` that is not
    ``None``, a ``bool`` or an exact ``tuple`` goes the full way to
    loguru, so its keywords are bound by loguru and the truth test of
    ``exc_info`` runs before loguru checks its sinks
    (PR85-R16-FAST-PATH-REGRESSION-TEST). The calls that loguru makes are
    watched in a process of its own, as a profile function of this
    process would replace a profiler that runs the tests, and the native
    profiler of ``cProfile`` cannot be put back on CPython 3.10 and 3.11
    (PR85-R17-PROFILER-RESTORE). The same calls run here as well, so the
    coverage of the early drop is measured.
    """
    my_class, tagged, _ = early_drop_classes()
    early_drops(my_class)
    full_calls(my_class, tagged)
    run_alone('drops_early_scenario')


def ignore_message(message: object) -> None:
    """Take a message of loguru and do nothing with it."""


def test_logurud_lets_loguru_bind_the_keywords() -> None:
    """Raise the binding error of loguru with or without a sink.

    A keyword of ``_log_kwargs`` with the name of a parameter of the loguru
    method makes loguru's own call fail before loguru checks its sinks, so
    the call fails the same way without a sink, with a sink above its level
    and with a sink that takes it (PR85-R16-LOGURU-KEYWORD).
    """
    independent: typing.Any = _independent_logger()
    logger_class: typing.Any = type(loguru_lib.logger)
    message_name: str = logger_class.info.__code__.co_varnames[1]

    class Tagged(loguru.Logurud):
        logger = independent

        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: collections.abc.Mapping[str, object] | None,
        ) -> dict[str, typing.Any]:
            """Send a keyword with the name of the message parameter."""
            return {message_name: 'tag'}

    tagged: typing.Any = Tagged

    def errors() -> list[tuple[type[BaseException], tuple[object, ...]]]:
        """Return the type and arguments of the error of each call."""
        found: list[tuple[type[BaseException], tuple[object, ...]]] = []
        calls: tuple[collections.abc.Callable[[], None], ...] = (
            lambda: tagged.info('value: %s', 1),
            lambda: tagged.log(20, 'value: %s', 1),
            lambda: tagged.info('value: %s', 1, extra={'eggs': 1}),
        )
        for call in calls:
            with pytest.raises(TypeError) as caught:
                call()
            found.append((type(caught.value), caught.value.args))
        return found

    without_sink: list[tuple[type[BaseException], tuple[object, ...]]] = (
        errors()
    )
    independent.add(ignore_message, level=40)
    above_level: list[tuple[type[BaseException], tuple[object, ...]]] = (
        errors()
    )
    independent.add(ignore_message, level=0)
    taken: list[tuple[type[BaseException], tuple[object, ...]]] = errors()
    assert without_sink == above_level
    assert without_sink == taken


def test_logurud_tests_exc_info_before_loguru_checks_its_sinks() -> None:
    """Emit a record to a sink that the truth test of ``exc_info`` adds.

    An exception instance can run code of its own when its truth value is
    read, such as adding a sink through loguru's ``add``, which also
    lowers the minimum level. That test runs before loguru looks at its
    sinks, so the new sink gets the record
    (PR85-R16-LOGURU-REENTRANT-SINK).
    """
    independent: typing.Any = _independent_logger()
    collected: list[str] = []

    def collect(message: typing.Any) -> None:
        """Note the message of the record."""
        collected.append(message.record['message'])

    class MyClass(loguru.Logurud):
        logger = independent

    class InstallingError(Exception):
        """An exception that adds a sink when its truth value is first read.

        loguru reads the truth value again while it emits the record, so
        the sink is added once per exception.
        """

        installed: bool = False

        def __bool__(self) -> bool:
            """Add a sink at level ``0`` on the first test."""
            if not self.installed:
                self.installed = True
                independent.add(collect, level=0)
            return True

    my_class: typing.Any = MyClass
    my_class.error('spam %s', 1, exc_info=InstallingError())
    assert collected == ['spam 1']

    independent.remove()
    independent.add(ignore_message, level=40)
    my_class.warning('eggs %s', 2, exc_info=InstallingError())
    assert collected == ['spam 1', 'eggs 2']


def no_sink_scenario() -> None:
    """Log without any sink, which is loguru with ``LOGURU_AUTOINIT=False``."""
    loguru_lib.logger.remove()

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    message: Stateful = Stateful('spam %s')
    my_class.critical('%s', Explosive())
    my_class.critical(Explosive())
    my_class.critical(message, 'eggs')
    my_class.critical('spam', 5)
    my_class.log(logging.CRITICAL, 'spam')
    assert message.conversions == 0

    with pytest.raises(TypeError, match='level must be an int or a str'):
        my_class.log(20.0, 'spam')


def test_logurud_without_a_sink() -> None:
    """Convert nothing without a sink, and still check the level (PR4-02)."""
    run_alone('no_sink_scenario')


def sink_filter_scenario() -> None:
    """Log to one sink that takes every level and whose filter takes none."""
    filtered: list[str] = []

    def reject(record: typing.Any) -> bool:
        """Note the formatted message and reject the record."""
        filtered.append(record['message'])
        return False

    loguru_lib.logger.remove()
    loguru_lib.logger.add(lambda message: None, level=0, filter=reject)

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    with pytest.raises(TypeError):
        my_class.debug('%d', 'bad')

    with pytest.raises(RuntimeError, match='converted to a string'):
        my_class.debug('%s', Explosive())

    message: Stateful = Stateful('spam %s')
    my_class.debug(message, 'eggs')
    assert message.conversions == 1
    assert filtered == ['spam eggs']


def test_logurud_formats_a_call_that_a_sink_filter_rejects() -> None:
    """Format a record before a sink filter sees it (PR4-R3-07).

    loguru checks the level and the disabled modules before it builds the
    record, and runs the filters of its sinks after the message has been
    formatted. A call that only a filter rejects is converted and
    formatted, and a ``%`` mismatch raises, as for a record that a sink
    takes.
    """
    run_alone('sink_filter_scenario')


def failing_scenario() -> None:
    """Fail, to show that a failure in a scenario reaches the test."""
    raise AssertionError('the scenario ran')


def test_a_failing_scenario_fails_its_test() -> None:
    """Report the failure of a scenario with its traceback."""
    with pytest.raises(AssertionError, match='the scenario ran'):
        run_alone('failing_scenario')


@pytest.mark.parametrize(
    ('texts', 'args', 'expected'),
    [
        (('spam %s', '{} eggs'), ('bacon',), 'spam bacon'),
        (('{} eggs', 'spam %s'), ('bacon',), 'bacon eggs'),
    ],
)
def test_logurud_converts_the_message_once(
    records: list[typing.Any],
    texts: tuple[str, ...],
    args: tuple[object, ...],
    expected: str,
) -> None:
    """Choose the format and fill it in from one conversion (R4-03).

    A message object whose text changes used to have its format chosen
    from the first text and its arguments formatted into the second. This
    is about a message object that comes with arguments. Without them the
    object goes to loguru, which converts it as it sees fit.
    """

    class MyClass(loguru.Logurud):
        pass

    message: Stateful = Stateful(*texts)
    MyClass().info(message, *args)
    assert message.conversions == 1
    assert [record['message'] for record in records] == [expected]


class Text:
    """A message object with a fixed text.

    Attributes:
        text: What ``str()`` returns.
    """

    def __init__(self, text: str) -> None:
        """Store the text."""
        self.text: str = text

    def __str__(self) -> str:
        """Return the text."""
        return self.text


def has_template(
    record: collections.abc.Mapping[str, object], template: object
) -> bool:
    """Return whether ``record`` has the ``template``, or has no template.

    ``record['template']`` came with loguru 0.8.0. A record of an older
    loguru has no such key, and then only the checks of the message and of
    the forwarding count (PR4-R3-08).

    Args:
        record: The loguru record.
        template: The template that the record should have.

    Returns:
        ``True`` when the record has that template or none at all.
    """
    return record.get('template', template) == template


#: Calls that 4.2.2 handed to loguru as they were, and their template.
TEMPLATE_CASES: tuple[tuple[object, tuple[object, ...], str], ...] = (
    ('spam', (), 'spam'),
    ('{spam} 100%', (), '{spam} 100%'),
    ('{} and {}', ('spam', 'eggs'), '{} and {}'),
    (Text('spam'), (), 'spam'),
    (Text('{spam} %s'), (), '{spam} %s'),
    (5, (), '5'),
    (None, (), 'None'),
)


@pytest.mark.parametrize(('message', 'args', 'template'), TEMPLATE_CASES)
def test_logurud_keeps_the_template_of_a_loguru_call(
    message: object, args: tuple[object, ...], template: str
) -> None:
    """Leave ``record['template']`` to loguru for its own calls (PR4-04).

    A sink filter or a patcher can select records by the message as it
    was written. A message object without arguments went in as the lazy
    argument of the message ``'{}'``, so a filter on its text dropped the
    record. The filter and the patcher see the same record on the class,
    on an instance and with an ``extra``.
    """
    patched: list[bool] = []
    taken: list[str] = []
    sink_id: int = loguru_lib.logger.add(
        lambda text: taken.append(text.record['message']),
        filter=lambda record: has_template(record, template),
        level=0,
    )

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.opt(depth=1).patch(
            lambda record: patched.append(has_template(record, template))
        )

    my_class: typing.Any = MyClass
    try:
        my_class.info(message, *args)
        my_class().warning(message, *args)
        my_class.log(logging.ERROR, message, *args, extra={'bacon': 1})
        my_class().info(message, *args, exc_info=True)
    finally:
        loguru_lib.logger.remove(sink_id)

    assert patched == [True] * 4
    # loguru formats a message only when it comes with arguments.
    text: str = str(message).format(*args) if args else str(message)
    assert taken == [text] * 4


def test_logurud_extra_with_a_bind_that_has_no_code(
    records: list[typing.Any],
) -> None:
    """Bind every key when ``bind`` is not a Python function (PR4-R3-02).

    A logger from the class body only has to provide the methods that the
    log methods call. When its ``bind`` has no code object, no parameter
    name is known, and every key goes to ``bind``.
    """
    real: loguru_lib.Logger = loguru_lib.logger.opt(depth=1)

    class Binder:
        """A callable object that binds values on ``real``."""

        def __call__(self, **values: object) -> 'loguru_lib.Logger':
            """Return ``real`` with ``values`` bound."""
            return real.bind(**values)

    class Wrapper:
        """A logger whose ``bind`` is an object, not a function."""

        bind = Binder()

    class MyClass(loguru.Logurud):
        logger = typing.cast('loguru_lib.Logger', Wrapper())

    MyClass.info('x', extra={'spam': 1})
    assert [dict(record['extra']) for record in records] == [{'spam': 1}]


@pytest.mark.parametrize(
    ('message', 'args', 'expected'),
    [
        ('pct %s', (5,), 'pct 5'),
        ('%(id)s', ({'id': 5},), '5'),
        (Text('spam %s'), ('eggs',), 'spam eggs'),
        (Text('spam {}'), ('eggs',), 'spam eggs'),
    ],
)
def test_logurud_template_of_a_formatted_call(
    records: list[typing.Any],
    message: object,
    args: tuple[object, ...],
    expected: str,
) -> None:
    """Pin the template ``'{}'`` of the calls that the mixin formats.

    Those are a ``%`` message with arguments and a message object with
    arguments, neither of which loguru can format. Their text is the one
    lazy argument of the message ``'{}'``.
    """

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    my_class.info(message, *args)
    assert [record['message'] for record in records] == [expected]
    assert has_template(records[0], '{}')


def test_logurud_hands_a_message_object_on_as_it_is(
    records: list[typing.Any],
) -> None:
    """Give a message object without arguments to loguru itself (PR4-04).

    The record is the one that the same call on a loguru logger gives,
    whatever loguru does with the object.
    """

    class MyClass(loguru.Logurud):
        pass

    loguru_lib.logger.info(Stateful('spam', 'eggs', 'bacon'))
    MyClass().info(Stateful('spam', 'eggs', 'bacon'))
    MyClass.info(Stateful('spam', 'eggs', 'bacon'), extra={'sausage': 1})
    direct, forwarded, translated = records
    assert forwarded['message'] == direct['message'] == translated['message']
    assert has_template(forwarded, direct.get('template'))
    assert has_template(translated, direct.get('template'))
    assert forwarded['function'] == direct['function']
    assert translated['function'] == direct['function']


def without_a_template_scenario() -> None:
    """Run the template tests on records without a ``template`` key.

    That is the record of a loguru release before 0.8.0. A patcher of the
    core runs before every other patcher, filter and sink, and takes the
    key out of each record.
    """

    def drop_template(record: typing.Any) -> None:
        """Take the template out, as loguru before 0.8.0 never set it."""
        record.pop('template', None)

    loguru_lib.logger.remove()
    loguru_lib.logger.configure(patcher=drop_template)

    for case in TEMPLATE_CASES:
        test_logurud_keeps_the_template_of_a_loguru_call(*case)

    collected: list[typing.Any] = []
    loguru_lib.logger.add(
        lambda message: collected.append(message.record), level=0
    )
    test_logurud_template_of_a_formatted_call(
        collected, 'pct %s', (5,), 'pct 5'
    )
    collected.clear()
    test_logurud_hands_a_message_object_on_as_it_is(collected)
    assert all('template' not in record for record in collected)
    for keywords in ({'extra': {'tag': 2}}, {'exc_info': ValueError('spam')}):
        collected.clear()
        test_logurud_formats_the_stored_brace_text(collected, keywords)
        assert collected
        assert all('template' not in record for record in collected)


def test_logurud_template_checks_without_a_template() -> None:
    """Check the template only where loguru records one (PR4-R3-08).

    ``record['template']`` came with loguru 0.8.0, and the package takes
    any loguru. On an older one the message and the forwarding are still
    checked.
    """
    run_alone('without_a_template_scenario')


def test_logurud_formats_in_every_method(records: list[typing.Any]) -> None:
    """Format ``%`` arguments in every log-level method."""

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    my_class.debug('%s', 'debug')
    my_class.info('%s', 'info')
    my_class.warning('%s', 'warning')
    my_class.error('%s', 'error')
    my_class.critical('%s', 'critical')
    my_class.exception('%s', 'exception')
    my_class.log(logging.INFO, '%s', 'log')

    assert [
        (record['level'].name, record['message']) for record in records
    ] == [
        ('DEBUG', 'debug'),
        ('INFO', 'info'),
        ('WARNING', 'warning'),
        ('ERROR', 'error'),
        ('CRITICAL', 'critical'),
        ('ERROR', 'exception'),
        ('INFO', 'log'),
    ]


def test_logurud_records_name_the_caller(records: list[typing.Any]) -> None:
    """Report the calling function in every record, not the mixin."""

    class MyClass(loguru.Logurud):
        pass

    class Bound(loguru.Logurud):
        logger = loguru_lib.logger.bind(spam='eggs').opt(depth=1)

    my_class: loguru.Logurud = MyClass()
    my_class.debug('debug')
    my_class.info('info')
    my_class.warning('warning')
    my_class.error('error')
    my_class.critical('critical')
    my_class.exception('exception')
    my_class.log(logging.INFO, 'log')
    my_class.info('extra', extra={'a': 1})
    my_class.info('exc_info', exc_info=True)
    my_class.info('%s', 'formatted')
    Bound().info('class body logger')
    Bound.info('class body logger on the class')
    Bound().info('%s', 'class body logger, formatted')
    Bound().exception('class body logger with the exception')

    assert len(records) == 14
    assert {record['function'] for record in records} == {
        'test_logurud_records_name_the_caller'
    }
    assert {record['file'].name for record in records} == {'test_logger.py'}


@pytest.fixture
def texts() -> collections.abc.Iterator[list[str]]:
    """Collect every record as its sink receives it, format included."""
    collected: list[str] = []
    sink_id: int = loguru_lib.logger.add(
        collected.append, format='<{level}> {message}', level=0
    )
    yield collected
    loguru_lib.logger.remove(sink_id)


def test_logurud_keeps_the_options_of_a_class_body_logger(
    records: list[typing.Any],
) -> None:
    """Hand a call that needs no translation to the logger as it is (PR4-03).

    A logger with ``opt(record=True)`` fills ``{record[...]}`` in. The log
    methods used to put their own ``opt()`` in front of every call, which
    resets that option, and the placeholder was logged as text. It has to
    work on the class before any instance exists and on an instance, and
    the record has to name the caller on both.
    """

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.opt(record=True, depth=1)

    template: str = '{record[level].name}'
    MyClass.info(template)
    MyClass.info('{record[level].name} {}', 'spam')
    my_class: loguru.Logurud = MyClass()
    my_class_logger: typing.Any = MyClass.logger
    my_class_instance_logger: typing.Any = my_class.logger
    assert my_class_logger is my_class_instance_logger
    my_class.info(template)
    my_class.debug(template)
    my_class.warning(template)
    my_class.error(template)
    my_class.critical(template)
    my_class.exception(template)
    my_class.log(logging.WARNING, template)
    my_class.log(25, template)
    my_class.info(template, stack_info=True, stacklevel=3, extra={})
    my_class.info(template, exc_info=None, extra=None)
    assert [record['message'] for record in records] == [
        'INFO',
        'INFO spam',
        'INFO',
        'DEBUG',
        'WARNING',
        'ERROR',
        'CRITICAL',
        'ERROR',
        'WARNING',
        'Level 25',
        'INFO',
        'INFO',
    ]
    assert {record['function'] for record in records} == {
        'test_logurud_keeps_the_options_of_a_class_body_logger'
    }
    assert {record['name'] for record in records} == {__name__}


def test_logurud_sets_its_own_options_for_a_translated_call(
    records: list[typing.Any],
) -> None:
    """Name the caller for the calls that the log methods translate.

    ``%`` formatting, ``exc_info`` and ``extra`` do not exist in loguru.
    Those calls go through ``opt()`` with the options of the log method,
    which resets ``record=True`` of the logger from the class body.
    """

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.opt(record=True, depth=1).bind(spam=1)

    template: str = '{record[level].name}'
    MyClass.info('%s eggs', 'spam')
    MyClass.info(template, extra={'eggs': 2})
    my_class: loguru.Logurud = MyClass()
    my_class.info('%s eggs', 'spam')
    my_class.info(template, extra={'eggs': 2})
    my_class.info(template, exc_info=True)
    my_class.exception(template, exc_info=False)
    assert [record['message'] for record in records] == [
        'spam eggs',
        template,
        'spam eggs',
        template,
        template,
        template,
    ]
    assert [dict(record['extra']) for record in records] == [
        {'spam': 1},
        {'spam': 1, 'eggs': 2},
        {'spam': 1},
        {'spam': 1, 'eggs': 2},
        {'spam': 1},
        {'spam': 1},
    ]
    assert {record['function'] for record in records} == {
        'test_logurud_sets_its_own_options_for_a_translated_call'
    }


def test_logurud_keeps_raw_colors_lazy_and_exception(
    records: list[typing.Any], texts: list[str]
) -> None:
    """Keep every other ``opt()`` option of a class-body logger (PR4-03)."""

    class Raw(loguru.Logurud):
        logger = loguru_lib.logger.opt(raw=True, depth=1)

    class Colors(loguru.Logurud):
        logger = loguru_lib.logger.opt(colors=True, depth=1)

    class Lazy(loguru.Logurud):
        logger = loguru_lib.logger.opt(lazy=True, depth=1)

    class WithException(loguru.Logurud):
        logger = loguru_lib.logger.opt(exception=True, depth=1)

    class NoCapture(loguru.Logurud):
        logger = loguru_lib.logger.opt(capture=False, depth=1)

    Raw().info('raw spam')
    Raw.info('raw {}', 'eggs')
    Colors().info('<red>coloured</red> spam')
    Colors.info('<red>coloured</red> {}', 'eggs')
    Lazy().info('lazy {}', lambda: 'spam')
    try:
        int('eggs')
    except ValueError:
        WithException().info('with the exception')

    NoCapture().info('not captured')
    # A raw record skips the format of the sink, line ending included. The
    # record with the exception has its traceback below the first line.
    assert texts[:2] == ['raw spam', 'raw eggs']
    assert [text.splitlines()[0] for text in texts[2:]] == [
        '<INFO> coloured spam',
        '<INFO> coloured eggs',
        '<INFO> lazy spam',
        '<INFO> with the exception',
        '<INFO> not captured',
    ]
    assert [bool(record['exception']) for record in records] == [
        False,
        False,
        False,
        False,
        False,
        True,
        False,
    ]
    assert {record['function'] for record in records} == {
        'test_logurud_keeps_raw_colors_lazy_and_exception'
    }


def test_logurud_leaves_the_depth_to_a_class_body_logger(
    records: list[typing.Any],
) -> None:
    """Report the frame that the depth of a class-body logger points at.

    The default logger has ``opt(depth=1)``, which is the caller of the
    log method. A logger from the class body without it names the log
    method for a call that is handed on as it is, as it did for a call on
    the class in 4.2.2. A translated call names the caller either way.
    """

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.bind(spam='eggs')

    MyClass.info('spam')
    MyClass().exception('spam')
    MyClass().info('%s', 'spam')
    assert [(record['function'], record['name']) for record in records] == [
        ('info', 'python_utils.loguru'),
        ('exception', 'python_utils.loguru'),
        ('test_logurud_leaves_the_depth_to_a_class_body_logger', __name__),
    ]


def test_logurud_attaches_exc_info(records: list[typing.Any]) -> None:
    """Attach the exception that ``exc_info`` asks for to the record."""

    class MyClass(loguru.Logurud):
        pass

    my_class: loguru.Logurud = MyClass()
    error: KeyError = KeyError('bacon')
    try:
        int('eggs')
    except ValueError:
        my_class.info('active', exc_info=True)
        my_class.info('instance', exc_info=error)
        my_class.info('triple', exc_info=(KeyError, error, None))
        my_class.info('none')
        my_class.info('off', exc_info=False)
        my_class.exception('exception')
        my_class.exception('exception off', exc_info=False)

    types: list[type[BaseException] | None] = [
        record['exception'] and record['exception'].type for record in records
    ]
    assert types == [
        ValueError,
        KeyError,
        KeyError,
        None,
        None,
        ValueError,
        None,
    ]
    assert records[1]['exception'].value is error


def test_logurud_suppresses_the_exception_of_a_class_body_logger(
    records: list[typing.Any],
) -> None:
    """Leave the traceback out for an explicit false ``exc_info`` (PR4-R3-03).

    A logger from the class body with ``opt(exception=True)`` attaches the
    active exception to its records. Without an ``exc_info`` the call goes
    to that logger as it is and keeps the option. ``exc_info=False`` asks
    for no traceback, with or without an ``extra``.
    """

    class MyClass(loguru.Logurud):
        logger = loguru_lib.logger.opt(exception=True, depth=1)

    try:
        int('eggs')
    except ValueError:
        MyClass.info('omitted')
        MyClass.info('none', exc_info=None)
        MyClass.info('false', exc_info=False)
        MyClass().info('false with extra', exc_info=False, extra={'a': 1})
        MyClass.warning('false', exc_info=False)
        MyClass.log(logging.ERROR, 'false', exc_info=False)
        MyClass().debug('{} false', 'spam', exc_info=False)
        MyClass.exception('false', exc_info=False)

    assert [
        (record['message'], record['exception'] and record['exception'].type)
        for record in records
    ] == [
        ('omitted', ValueError),
        ('none', ValueError),
        ('false', None),
        ('false with extra', None),
        ('false', None),
        ('false', None),
        ('spam false', None),
        ('false', None),
    ]
    assert {record['function'] for record in records} == {
        'test_logurud_suppresses_the_exception_of_a_class_body_logger'
    }


@pytest.mark.parametrize(
    ('level', 'name'),
    [
        (logging.DEBUG, 'DEBUG'),
        (logging.INFO, 'INFO'),
        (logging.WARNING, 'WARNING'),
        (logging.ERROR, 'ERROR'),
        (logging.CRITICAL, 'CRITICAL'),
        (0, 'Level 0'),
        (25, 'Level 25'),
        (True, 'Level 1'),
    ],
)
def test_logurud_log_names_the_logging_levels(
    records: list[typing.Any], level: int, name: str
) -> None:
    """Log the standard ``logging`` levels under their loguru names."""

    class MyClass(loguru.Logurud):
        pass

    MyClass().log(level, 'spam')
    assert records[0]['level'].name == name
    assert records[0]['level'].no == level


class _HookedInt(int):
    """An ``int`` level that records every method of it that runs."""

    calls: typing.ClassVar[list[str]] = []

    def __hash__(self) -> int:
        _HookedInt.calls.append('hash')
        return 1

    def __eq__(self, other: object) -> bool:
        _HookedInt.calls.append('eq')
        return True

    def __index__(self) -> int:
        _HookedInt.calls.append('index')
        return 40

    def __int__(self) -> int:
        _HookedInt.calls.append('int')
        return 40

    def __format__(self, spec: str) -> str:
        _HookedInt.calls.append('format')
        return 'hooked'


class _HookedStr(str):
    """A ``str`` level that records every method of it that runs."""

    calls: typing.ClassVar[list[str]] = []

    def __hash__(self) -> int:
        _HookedStr.calls.append('hash')
        return 1

    def __eq__(self, other: object) -> bool:
        _HookedStr.calls.append('eq')
        return True

    def __str__(self) -> str:
        _HookedStr.calls.append('str')
        return 'ERROR'


@pytest.mark.parametrize(
    ('level', 'name', 'number'),
    [
        (_HookedInt(20), 'INFO', 20),
        (_HookedInt(25), 'Level 25', 25),
        (_HookedStr('INFO'), 'INFO', 20),
        (_HookedStr('WARNING'), 'WARNING', 30),
    ],
    ids=['int 20', 'int 25', 'str INFO', 'str WARNING'],
)
def test_logurud_log_uses_the_stored_level(
    records: list[typing.Any], level: typing.Any, name: str, number: int
) -> None:
    """Log at the level that an ``int`` or ``str`` subclass stores (PR4-R9-3).

    The level is copied to a plain ``int`` or ``str`` after its type is
    checked, so neither the lookup of the ``logging`` level name nor
    `loguru` runs a method of the subclass.
    """

    class MyClass(loguru.Logurud):
        pass

    _HookedInt.calls.clear()
    _HookedStr.calls.clear()
    MyClass().log(level, 'spam')
    assert [(r['level'].name, r['level'].no) for r in records] == [
        (name, number)
    ]
    assert _HookedInt.calls == []
    assert _HookedStr.calls == []


def test_logurud_log_keeps_the_level_errors_of_loguru() -> None:
    """Leave an ``int`` or ``str`` level that loguru rejects to loguru."""

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    sink_id: int = loguru_lib.logger.add(lambda message: None, level=0)
    try:
        with pytest.raises(ValueError, match='positive integer'):
            my_class.log(-1, 'spam')

        with pytest.raises(ValueError, match='does not exist'):
            my_class.log('SPAM', 'spam')
    finally:
        loguru_lib.logger.remove(sink_id)


#: Levels that equal the ``int`` 20 or hold it, without being a level.
NOT_A_LEVEL: tuple[object, ...] = (
    20.0,
    2.5,
    decimal.Decimal(20),
    fractions.Fraction(20),
    20 + 0j,
    [20],
    {20},
    None,
    b'INFO',
)


@pytest.mark.parametrize('level', NOT_A_LEVEL, ids=repr)
def test_logurud_log_translates_integers_only(
    records: list[typing.Any], level: object
) -> None:
    """Reject a level that is not an ``int`` or a ``str`` (R4-04).

    A float, ``Decimal``, ``Fraction`` or complex 20 equals the ``int`` 20
    and has its hash, so a dictionary of level numbers finds ``INFO`` for
    it. A level that cannot be hashed is not looked up either.
    """

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    with pytest.raises(TypeError, match='level must be an int or a str'):
        my_class.log(level, 'spam')

    assert records == []


@pytest.mark.parametrize('level', [20.0, 25.0, decimal.Decimal(25)], ids=repr)
def test_logurud_log_rejects_a_level_that_loguru_has_cached(
    records: list[typing.Any], level: typing.Any
) -> None:
    """Reject a level of the wrong type whatever loguru has seen (PR4-02).

    loguru looks a level up in a dictionary before it checks the type.
    Once the ``int`` has been logged, a float that equals it finds that
    entry, and loguru emits the record.
    """

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    loguru_lib.logger.log(int(level), 'warm')
    loguru_lib.logger.log(level, 'taken by loguru')
    assert [record['message'] for record in records] == [
        'warm',
        'taken by loguru',
    ]
    del records[:]

    with pytest.raises(TypeError, match='level must be an int or a str'):
        my_class.log(level, 'spam')

    with pytest.raises(TypeError, match=r'got \w+: '):
        MyClass.log(level, '%s', 'spam', extra={'eggs': 1})

    assert records == []


class Recorder:
    """A stand-in for a loguru logger that records every call.

    Attributes:
        calls: The name of every method that was called.
    """

    def __init__(self) -> None:
        """Start without calls."""
        self.calls: list[str] = []

    def opt(self, **options: object) -> 'Recorder':
        """Record the call and stay the same logger."""
        self.calls.append('opt')
        return self

    def log(self, level: object, message: object, *args: object) -> None:
        """Record the call."""
        self.calls.append('log')


@pytest.mark.parametrize('level', NOT_A_LEVEL, ids=repr)
def test_logurud_log_checks_the_level_before_loguru(level: object) -> None:
    """Raise for a level of the wrong type before loguru is asked (PR4-02).

    loguru returns early when it has no sink, so its own check depends on
    how it is configured as well.
    """
    recorder: Recorder = Recorder()
    stand_in: typing.Any = recorder

    class MyClass(loguru.Logurud):
        logger = stand_in

    my_class: typing.Any = MyClass
    with pytest.raises(TypeError, match='level must be an int or a str'):
        my_class.log(level, 'spam')

    assert recorder.calls == []
    my_class.log('INFO', 'spam')
    my_class.log(20, 'spam')
    my_class.log(True, 'spam')
    assert recorder.calls == ['log', 'log', 'log']


class Unshowable:
    """A value whose ``repr`` raises."""

    def __repr__(self) -> str:
        """Fail as a ``__repr__`` of its own can."""
        raise RuntimeError('no repr')


@pytest.mark.parametrize(
    ('level', 'shown'),
    [
        ([10**5000], '[<int of 16610 bits>]'),
        (Unshowable(), '<Unshowable object>'),
    ],
    ids=['digits', 'repr'],
)
def test_logurud_log_level_that_cannot_be_shown(
    level: object, shown: str
) -> None:
    """Raise the ``TypeError`` for a level without a text (PR4-R7-05).

    The message holds the ``repr`` of the level. A list with an int of
    5,001 digits raised the ``ValueError`` of the digit limit instead, and
    a ``__repr__`` that raises raised its own error. The items of a list
    are shown one by one now, and no ``repr`` of the caller is called
    (R9-ERROR-01).
    """
    recorder: Recorder = Recorder()
    stand_in: typing.Any = recorder

    class MyClass(loguru.Logurud):
        logger = stand_in

    my_class: typing.Any = MyClass
    with pytest.raises(TypeError) as caught:
        my_class.log(level, 'spam')

    assert str(caught.value) == (
        f'level must be an int or a str, got {type(level).__name__}: {shown}'
    )
    assert recorder.calls == []


def test_logurud_new_forwards_arguments() -> None:
    """Keep the value of a built-in type that is created in ``__new__``."""

    class LoggedInt(loguru.Logurud, int):
        pass

    number: loguru.Logurud = LoggedInt(5)
    octal: loguru.Logurud = LoggedInt('7', base=8)
    assert isinstance(number, int)
    assert isinstance(octal, int)
    assert number == 5
    assert octal == 7


@pytest.mark.parametrize(
    ('base', 'args'),
    [
        (int, ([1],)),
        (int, (None,)),
        (tuple, (5,)),
    ],
)
def test_logurud_new_keeps_the_error_of_a_builtin(
    base: type, args: tuple[object, ...]
) -> None:
    """Raise the ``TypeError`` of a built-in type that rejects its value."""
    logged: type = type('LoggedBuiltin', (loguru.Logurud, base), {})
    with pytest.raises(TypeError):
        logged(*args)


@pytest.mark.parametrize(
    ('base', 'args'),
    [
        (int, ([1],)),
        (int, (None,)),
        (float, (None,)),
        (str, ('spam', 'eggs')),
        (tuple, (5,)),
    ],
)
def test_logurud_new_keeps_the_error_of_a_builtin_with_init(
    base: type, args: tuple[object, ...]
) -> None:
    """Raise the error of a built-in base under a Python ``__init__``.

    A native allocator rejects a value at the call, so no frame tells it
    from arguments that only ``__init__`` takes, and a second call without
    the arguments returned the default value (PR4-R4-01).
    """

    def accept(self: object, *args: object) -> None:
        """Accept every argument, as the ``__init__`` of the class."""

    logged: type = type(
        'LoggedBuiltin', (loguru.Logurud, base), {'__init__': accept}
    )
    with pytest.raises(TypeError):
        logged(*args)


def test_logurud_new_keeps_the_error_of_int_with_init() -> None:
    """Raise the ``TypeError`` of ``int`` for ``None`` and for a list."""

    class Number(loguru.Logurud, int):
        def __init__(self, value: object) -> None:
            """Accept the value that ``int`` gets."""

    made: typing.Any = Number(5)
    assert made == 5
    with pytest.raises(TypeError):
        Number(None)

    with pytest.raises(TypeError):
        Number([1])


def refuse_int() -> int:
    """Raise the ``TypeError`` of a value that is no number."""
    raise TypeError('no int for you')


class Unconvertible:
    """An object whose conversion to ``int`` raises ``TypeError``."""

    def __int__(self) -> int:
        """Refuse the conversion from Python code, in a frame of its own."""
        return refuse_int()


def test_logurud_new_keeps_the_error_of_a_conversion_method() -> None:
    """Raise a ``TypeError`` from the ``__int__`` that ``int`` calls.

    The class has an ``__init__``, so a ``TypeError`` of ``int.__new__``
    could be about arguments for it. This one comes from Python code that
    ``int.__new__`` ran, and a second call without the argument returned
    ``0`` (PR4-R3-01).
    """

    class Number(loguru.Logurud, int):
        def __init__(self, *args: object) -> None:
            """Accept what ``int`` accepts."""

    with pytest.raises(TypeError, match='no int for you'):
        Number(Unconvertible())

    made: typing.Any = Number(5)
    assert made == 5


def cls_only(cls: type[typing.Any]) -> typing.Any:
    """Advertise a ``__new__`` that takes no constructor arguments."""
    return object.__new__(cls)


class Decorated:
    """A base class whose ``__new__`` advertises less than it takes."""

    size: int

    def __new__(cls, value: typing.Any = ()) -> 'Decorated':
        """Store the length of ``value`` on the new instance."""
        self: Decorated = object.__new__(cls)
        self.size = len(value)
        return self


# What ``functools.wraps`` does as a decorator.
functools.update_wrapper(vars(Decorated)['__new__'].__func__, cls_only)


def test_logurud_new_keeps_the_error_of_a_decorated_new() -> None:
    """Bind against the ``__new__`` that is called, not what it wraps."""

    class MyClass(loguru.Logurud, Decorated):
        def __init__(self, value: typing.Any = ()) -> None:
            """Accept the same value as ``Decorated.__new__``."""

    my_class: typing.Any = MyClass('eggs')
    assert my_class.size == 4
    with pytest.raises(TypeError, match='len'):
        MyClass(5)


class Misadvertised:
    """A base class whose ``__new__`` advertises a valid, wrong signature.

    Attributes:
        calls: How many times ``__new__`` ran.
    """

    calls: typing.ClassVar[int] = 0
    size: int

    def __new__(cls, value: typing.Any = ()) -> 'Misadvertised':
        """Store the length of ``value`` on the new instance."""
        Misadvertised.calls += 1
        self: Misadvertised = object.__new__(cls)
        self.size = len(value)
        return self


vars(Misadvertised)['__new__'].__func__.__signature__ = inspect.signature(
    cls_only
)


def test_logurud_new_keeps_the_error_of_a_misadvertised_new() -> None:
    """Judge a ``TypeError`` by where it was raised (PR4-01)."""

    class MyClass(loguru.Logurud, Misadvertised):
        def __init__(self, value: typing.Any = ()) -> None:
            """Accept the same value as ``Misadvertised.__new__``."""

    Misadvertised.calls = 0
    my_class: typing.Any = MyClass('eggs')
    assert my_class.size == 4
    with pytest.raises(TypeError, match='len'):
        MyClass(5)

    assert Misadvertised.calls == 2


def test_logurud_new_falls_back_without_arguments() -> None:
    """Keep working with a base ``__new__`` that takes no arguments."""

    class Plain:
        def __new__(cls) -> 'Plain':
            """Create the instance without any constructor arguments."""
            return super().__new__(cls)

    class MyClass(loguru.Logurud, Plain):
        def __init__(self, value: int) -> None:
            """Store the value on the instance."""
            self.value: int = value

    my_class: loguru.Logurud = MyClass(5)
    assert isinstance(my_class, MyClass)
    assert my_class.value == 5


def test_logurud_new_accepts_arguments_for_init() -> None:
    """Keep accepting arguments that only ``__init__`` uses."""

    class MyClass(loguru.Logurud):
        def __init__(self, value: int, name: str = 'spam') -> None:
            """Store both arguments on the instance."""
            self.value: int = value
            self.name: str = name

    my_class: loguru.Logurud = MyClass(1, name='eggs')
    assert isinstance(my_class, MyClass)
    assert (my_class.value, my_class.name) == (1, 'eggs')


#: Marks a name that the namespace of a class does not hold.
MISSING: object = object()


@pytest.fixture
def logurud_namespace() -> collections.abc.Iterator[None]:
    """Give ``Logurud`` its namespace back after a test changed it."""
    names: tuple[str, ...] = ('logger', '_python_utils_logger')
    saved: dict[str, object] = {
        name: vars(loguru.Logurud).get(name, MISSING) for name in names
    }
    yield
    for name, value in saved.items():
        if value is MISSING:
            if name in vars(loguru.Logurud):
                delattr(loguru.Logurud, name)
        else:
            setattr(loguru.Logurud, name, value)


def test_logurud_default_logger_after_an_assignment_is_deleted(
    logurud_namespace: None,
) -> None:
    """Restore the default loggers once ``Logurud.logger`` is deleted.

    Assigning a logger to ``Logurud`` itself replaced the only default
    lookup, so after deleting it again ``Logurud`` and every subclass
    without a logger of its own had none, and class-level logging raised
    ``AttributeError`` (S14, review PR4-R6-06).
    """

    class Child(loguru.Logurud):
        pass

    custom: loguru_lib.Logger = loguru_lib.logger.bind(spam='eggs')
    loguru.Logurud.logger = custom
    child_logger: typing.Any = Child.logger
    assert child_logger is custom
    made: typing.Any = Child()
    made_logger: typing.Any = made.logger
    assert made_logger is custom
    del loguru.Logurud.logger
    child_logger = Child.logger
    assert child_logger is not custom
    child_logger = Child.logger
    assert isinstance(child_logger, type(custom))
    made = Child()
    made_logger = made.logger
    child_logger = Child.logger
    assert made_logger is child_logger
    logurud_logger: typing.Any = loguru.Logurud.logger
    child_logger = Child.logger
    assert logurud_logger is not child_logger
    made = loguru.Logurud()
    made_logger = made.logger
    logurud_logger = loguru.Logurud.logger
    assert made_logger is logurud_logger


def test_logurud_messages_run_no_code_of_the_caller() -> None:
    """Show a level or a key without running code of it (R9-ERROR-01).

    The type of the level was named through an attribute lookup that a
    metaclass intercepts, and its value through its own ``repr``.
    """
    from _python_utils_tests.test_shown import Calls, hostile

    calls: Calls = Calls()

    class Meta(type):
        """A metaclass whose lookups record and raise once armed."""

        def __getattribute__(cls, name: str) -> typing.Any:
            if calls.armed:
                calls.names.append(name)
                raise RuntimeError(name)
            return super().__getattribute__(name)

    recorder: Recorder = Recorder()
    stand_in: typing.Any = recorder

    class MyClass(loguru.Logurud):
        logger = stand_in

    my_class: typing.Any = MyClass
    odd: object = Meta('Odd', (), {})()
    level: object = hostile(float, calls, 'Level')(20.5)

    def loud(self: object, *args: object) -> str:
        calls.names.append('conversion')
        raise RuntimeError('conversion')

    # The key is hashed to be bound, so only its conversions are watched.
    key_class: type = type(
        'Key',
        (str,),
        {'__repr__': loud, '__str__': loud, '__format__': loud},
    )
    key: str = key_class(BIND_PARAMETERS[0])
    calls.armed = True
    with pytest.raises(TypeError) as by_type:
        my_class.log(odd, 'spam')
    with pytest.raises(TypeError) as by_value:
        my_class.log(level, 'spam')

    calls.armed = False
    assert str(by_type.value) == (
        'level must be an int or a str, got Odd: <Odd object>'
    )
    assert str(by_value.value) == (
        'level must be an int or a str, got Level: 20.5'
    )
    assert calls.names == []
    assert recorder.calls == []

    class Plain(loguru.Logurud):
        pass

    calls.armed = True
    with pytest.raises(TypeError) as by_key:
        Plain.info('x', extra={key: 1})

    calls.armed = False
    assert str(by_key.value).startswith(f'extra key {BIND_PARAMETERS[0]!r} ')
    assert calls.names == []


@pytest.mark.parametrize('kind', ['object', 'body'])
def test_logurud_new_with_an_allocator_object(kind: str) -> None:
    """Retry without arguments for an allocator object (PR4-R8-01)."""
    from _python_utils_tests.test_logged import (
        Allocator,
        Rejecting,
        logged_child,
    )

    if kind == 'object':
        made: typing.Any = logged_child(loguru.Logurud, Allocator())(5)
        assert made.value == 5
    else:
        with pytest.raises(TypeError, match='rejected in the body'):
            logged_child(loguru.Logurud, Rejecting())(5)


class BindWrapper:
    """A logger wrapper whose ``bind`` takes its receiver positionally only.

    Every other attribute is the one of the loguru logger it wraps.
    """

    def __init__(self, wrapped: typing.Any) -> None:
        """Wrap a loguru logger."""
        self.wrapped: typing.Any = wrapped

    def bind(self, /, prefix: str = '', **values: object) -> typing.Any:
        """Bind ``values`` on the wrapped logger, after ``prefix``."""
        prefixed: dict[str, object] = {
            prefix + key: value for key, value in values.items()
        }
        return self.wrapped.bind(**prefixed)

    def __getattr__(self, name: str) -> typing.Any:
        """Return the attribute of the wrapped logger."""
        return getattr(self.wrapped, name)


@pytest.mark.parametrize('key', ['self', 'values', 'wrapped'])
def test_logurud_extra_with_a_positional_only_receiver_of_bind(
    records: list[typing.Any], key: str
) -> None:
    """Bind a key named like a positional-only parameter (PR4-R8-02).

    The names of every parameter of ``bind`` were reserved, also the ones
    that a keyword argument cannot reach, such as a receiver ``self``
    before ``/``, so ``extra={'self': 1}`` raised the reserved-key
    ``TypeError``. Only the parameters that a keyword can bind are reserved
    now, which here is ``prefix``.
    """
    stand_in: typing.Any = BindWrapper(loguru_lib.logger)

    class Child(loguru.Logurud):
        logger = stand_in

    Child.info('x', extra={key: 1})
    assert [dict(record['extra']) for record in records] == [{key: 1}]
    with pytest.raises(TypeError, match="extra key 'prefix'"):
        Child.info('x', extra={'prefix': 2})
    assert len(records) == 1


def _bind_with_tenant(self: object, tenant: object = None) -> None:
    """A ``bind`` whose parameter ``tenant`` a keyword can reach."""


class _ClaimsBoundBind:
    """A ``bind`` that claims to be a bound method of ``_bind_with_tenant``.

    Calling it binds every keyword on the `loguru` logger, so ``tenant``
    is an ordinary key for it.
    """

    __class__: typing.Any = types.MethodType
    __func__: typing.Any = _bind_with_tenant

    def __call__(self, **values: object) -> typing.Any:
        """Bind ``values`` on the `loguru` logger."""
        return loguru_lib.logger.bind(**values)


class _ClaimsBindLogger:
    """A class-body logger whose ``bind`` is a ``_ClaimsBoundBind``."""

    bind: typing.Any = _ClaimsBoundBind()


def test_logurud_extra_reserves_by_the_type_of_bind(
    records: list[typing.Any],
) -> None:
    """Read the parameters of ``bind`` only from a real function (PR4-R9-8).

    The ``bind`` here claims ``types.MethodType`` as its ``__class__`` and
    a ``__func__`` with the parameter ``tenant``, which ``isinstance``
    believed, so ``extra={'tenant': 1}`` raised the reserved-key
    ``TypeError`` although calling ``bind`` takes the key.
    """

    class Child(loguru.Logurud):
        logger = typing.cast(typing.Any, _ClaimsBindLogger())

    Child.info('x', extra={'tenant': 1})
    assert [dict(record['extra']) for record in records] == [{'tenant': 1}]


#: Each ``bind`` with the names that ``_bind_parameters`` reserves for it.
BIND_CASES: list[tuple[object, frozenset[str]]] = [
    (_bind_with_tenant, frozenset({'self', 'tenant'})),
    (int.__new__, frozenset()),
    (object.__init__, frozenset()),
    (_ClaimsBoundBind(), frozenset()),
]


@pytest.mark.parametrize(
    ('bind', 'expected'),
    BIND_CASES,
    ids=['function', 'native new', 'native init', 'claims method'],
)
def test_logurud_bind_parameters(
    bind: object, expected: frozenset[str]
) -> None:
    """Read parameters only from a function written in Python (PR4-R9-8).

    On PyPy the native methods are functions too, with a code object that
    is not a ``types.CodeType``, so both checks are needed. The names of
    the last code object are kept, so a second read gives them again.
    """
    bind_parameters: typing.Any = vars(loguru)['_bind_parameters']
    first: frozenset[str] = bind_parameters(bind)
    again: frozenset[str] = bind_parameters(bind)
    assert first == expected
    assert again == expected


class Pairs(list[tuple[object, object]]):
    """A list of pairs, which ``dict`` takes but which is no mapping."""


@pytest.mark.parametrize(
    ('extra', 'message'),
    [
        ([('a', 1)], "extra must be a mapping, got list: [('a', 1)]"),
        (Pairs([('a', 1)]), "extra must be a mapping, got Pairs: [('a', 1)]"),
        ({1: 2}, 'extra key 1 is not a str'),
        ({'a': 1, b'b': 2}, "extra key b'b' is not a str"),
    ],
    ids=['list', 'list subclass', 'int key', 'bytes key'],
)
def test_logurud_extra_that_cannot_be_bound(
    records: list[typing.Any], extra: typing.Any, message: str
) -> None:
    """Reject an ``extra`` that ``bind`` cannot take (PR4-R9-1).

    4.2.2 nested any ``extra`` under the key ``'extra'``. Since it is
    bound, a list raised ``AttributeError`` from inside the mixin and a
    key that is not a string the ``TypeError`` of the interpreter, which
    named neither. Both raise a ``TypeError`` that names the value now,
    before anything is logged, in every call shape.
    """

    class MyClass(loguru.Logurud):
        pass

    calls: tuple[collections.abc.Callable[[], object], ...] = (
        lambda: MyClass.info('x', extra=extra),
        lambda: MyClass().warning('x', extra=extra),
        lambda: MyClass.log(20, 'x', extra=extra),
        lambda: MyClass.exception('x', extra=extra),
    )
    for call in calls:
        with pytest.raises(TypeError) as caught:
            call()
        assert str(caught.value) == message

    assert records == []


class _HookedKey(str):
    """An ``extra`` key whose hash and comparisons lie and are recorded."""

    calls: typing.ClassVar[list[str]] = []

    def __hash__(self) -> int:
        _HookedKey.calls.append('hash')
        return 1

    def __eq__(self, other: object) -> bool:
        _HookedKey.calls.append('eq')
        return False

    def __str__(self) -> str:
        _HookedKey.calls.append('str')
        return 'spam'


def test_logurud_extra_key_of_a_str_subclass(
    records: list[typing.Any],
) -> None:
    """Bind an ``extra`` key by the text it stores (PR4-R9-4).

    The key is copied to a plain ``str`` before the check for the reserved
    names of ``bind``, so a key that hashes and compares as no other
    string is still recognised, and no method of the key runs.
    """

    class MyClass(loguru.Logurud):
        pass

    # Building the two dictionaries hashes their keys, outside the call.
    tenant: dict[str, int] = {_HookedKey('tenant'): 1}
    reserved: dict[str, int] = {_HookedKey('_Logger__self'): 1}
    _HookedKey.calls.clear()
    MyClass.info('x', extra=tenant)
    assert [record['extra'] for record in records] == [{'tenant': 1}]
    assert [type(key) for key in records[0]['extra']] == [str]

    with pytest.raises(TypeError) as caught:
        MyClass.info('x', extra=reserved)
    assert str(caught.value) == (
        "extra key '_Logger__self' is the name of a parameter of the "
        'loguru bind method and cannot be bound'
    )
    assert len(records) == 1
    assert _HookedKey.calls == []


#: The log methods of ``Logurud`` with the leading arguments they take.
_EXTRA_METHODS: list[tuple[str, tuple[object, ...]]] = [
    ('debug', ()),
    ('info', ()),
    ('warning', ()),
    ('error', ()),
    ('critical', ()),
    ('exception', ()),
    ('log', (20,)),
]


def _call_with_extra(
    cls: type, method: str, leading: tuple[object, ...], **kwargs: object
) -> None:
    """Call ``method`` of ``cls`` with the message ``'x'`` and ``kwargs``."""
    log: typing.Any = getattr(cls, method)
    log(*leading, 'x', **kwargs)


class _FalseMapping(dict[str, object]):
    """A mapping with entries whose truth value is false."""

    def __bool__(self) -> bool:
        return False


@pytest.mark.parametrize(
    ('extra', 'exc_info', 'message'),
    [
        ([], None, 'extra must be a mapping, got list: []'),
        ([], False, 'extra must be a mapping, got list: []'),
        ((), None, 'extra must be a mapping, got tuple: ()'),
        (0, None, 'extra must be a mapping, got int: 0'),
        ('', None, "extra must be a mapping, got str: ''"),
        (_FalseMapping({'1': 2}), None, None),
    ],
    ids=['list', 'list exc_info False', 'tuple', 'zero', 'empty str', 'ok'],
)
def test_logurud_extra_checked_before_forwarding(
    records: list[typing.Any],
    extra: typing.Any,
    exc_info: typing.Any,
    message: str | None,
) -> None:
    """Check every ``extra`` but ``None`` first (PR85-R9-EXTRA).

    A false ``extra`` counted as no ``extra``, so an empty list went to the
    logger unchecked, and with ``exc_info=False`` it took the translated
    path, which skipped the check as well.
    """

    class Child(loguru.Logurud):
        pass

    for method, leading in _EXTRA_METHODS:
        if message is None:
            _call_with_extra(
                Child, method, leading, extra=extra, exc_info=exc_info
            )
            continue
        with pytest.raises(TypeError) as caught:
            _call_with_extra(
                Child, method, leading, extra=extra, exc_info=exc_info
            )
        assert str(caught.value) == message

    if message is None:
        assert len(records) == len(_EXTRA_METHODS)
    else:
        assert records == []


def test_logurud_extra_of_a_false_mapping_keeps_its_fields(
    records: list[typing.Any],
) -> None:
    """Bind the entries of a mapping whose truth value is false.

    The entries are read once and decide, not the ``__bool__`` of the
    mapping, which dropped every field (PR85-R9-EXTRA).
    """

    class Child(loguru.Logurud):
        pass

    Child.info('x', extra=_FalseMapping(tenant='spam'))
    assert [dict(record['extra']) for record in records] == [
        {'tenant': 'spam'}
    ]


def test_logurud_empty_extra_is_forwarded(records: list[typing.Any]) -> None:
    """Forward a call with an empty mapping as one without ``extra``.

    The options of the class-body logger then stay, as they do for a call
    without ``extra`` (PR85-R9-EXTRA).
    """

    class Child(loguru.Logurud):
        logger = loguru_lib.logger.opt(record=True, depth=1)

    Child.info('{record[level].name}', extra={})
    assert [record['message'] for record in records] == ['INFO']


@pytest.mark.parametrize(
    ('order', 'kind'),
    [('Logged, Logurud', 'loguru'), ('Logurud, Logged', 'logging')],
)
@pytest.mark.parametrize('when', ['class', 'instance', 'class after'])
def test_class_with_both_mixins(
    records: list[typing.Any],
    caplog: pytest.LogCaptureFixture,
    order: str,
    kind: str,
    when: str,
) -> None:
    """Log through the last of the two mixins (PR85-R10-LOGGER-01).

    In 4.2.2 each constructor assigned its logger and then called the next
    one, so the mixin later in the method resolution order won: loguru for
    ``(Logged, Logurud)`` and logging for ``(Logurud, Logged)``. The branch
    took the default logger of the first mixin and the methods of the
    other, so ``Both().info('value: %s', 1)`` failed at ``target.opt``. Now
    the logger and its methods both come from the last mixin, on first
    use too (S14, S16).
    """
    mixins: dict[str, type] = {
        'Logged': logger_module.Logged,
        'Logurud': loguru.Logurud,
    }
    bases: tuple[type, ...] = tuple(mixins[part] for part in order.split(', '))
    both: typing.Any = type('Both', bases, {})
    caplog.set_level(logging.INFO, logger=both.__module__)
    target: typing.Any = both() if when == 'instance' else both
    if when == 'class after':
        both()
    target.info('value: %s', 1)

    loguru_messages: list[str] = [record['message'] for record in records]
    logging_messages: list[str] = [
        record.getMessage()
        for record in caplog.records
        if record.name.endswith('Both')
    ]
    if kind == 'loguru':
        assert (loguru_messages, logging_messages) == (['value: 1'], [])
    else:
        assert (loguru_messages, logging_messages) == ([], ['value: 1'])


def test_class_with_both_mixins_keeps_its_own_logger(
    records: list[typing.Any],
) -> None:
    """Keep a logger and a method of the class itself (PR85-R10-LOGGER-01)."""
    calls: list[str] = []

    def create(cls: type) -> typing.Any:
        calls.append('own factory')
        return loguru_lib.logger

    # Built with `type`, as the type checkers refuse two bases whose
    # `logger` annotations differ.
    both: type = type(
        'Both',
        (logger_module.Logged, loguru.Logurud),
        {'_create_logger': classmethod(create)},
    )
    child: typing.Any = type('Child', (both,), {})
    child.info('value: %s', 1)
    assert calls == ['own factory']
    assert [record['message'] for record in records] == ['value: 1']


class _BraceText(str):
    """A ``%`` template whose ``__str__`` gives a brace template."""

    def __str__(self) -> str:
        return '{} {}'


class _NoteObject:
    """A message object that is no string, converted by ``str()``."""

    def __str__(self) -> str:
        return 'note: %s'


@pytest.mark.parametrize(
    ('message', 'expected'),
    [
        (_BraceText('value: %s'), 'value: 1'),
        (_NoteObject(), 'note: 1'),
    ],
    ids=['str subclass', 'object'],
)
def test_logurud_renders_the_stored_text(
    records: list[typing.Any], message: object, expected: str
) -> None:
    """Format the stored text of a ``str`` subclass (PR85-R10-LOGGER-02).

    The forwarding check read the stored ``%`` template, and the lazy
    renderer called ``str()`` again, whose ``'{} {}'`` picked brace
    formatting and raised ``IndexError`` for one argument. A message that
    is no string is still converted by ``str()``, once the record is
    emitted.
    """

    class MyClass(loguru.Logurud):
        pass

    MyClass.info(message, 1)
    assert [record['message'] for record in records] == [expected]


@pytest.mark.parametrize('order', ['Logged, Logurud', 'Logurud, Logged'])
@pytest.mark.parametrize('when', ['class', 'instance'])
def test_class_with_both_mixins_keeps_an_explicit_logger(
    records: list[typing.Any],
    caplog: pytest.LogCaptureFixture,
    order: str,
    when: str,
) -> None:
    """Log through a ``logger`` of the class body (PR85-R10-LOGGER-01).

    The logger fits the mixin that comes last, whose methods the class
    takes, and wins over both defaults, before and after instantiation.
    """
    mixins: dict[str, type] = {
        'Logged': logger_module.Logged,
        'Logurud': loguru.Logurud,
    }
    bases: tuple[type, ...] = tuple(mixins[name] for name in order.split(', '))
    custom: object
    if bases[-1] is loguru.Logurud:
        custom = loguru_lib.logger.bind(custom='yes')
    else:
        custom = logging.getLogger('python_utils_tests.custom_both')
    caplog.set_level(logging.INFO, logger='python_utils_tests.custom_both')
    both: typing.Any = type('Both', bases, {'logger': custom})
    target: typing.Any = both() if when == 'instance' else both
    target.info('value: %s', 1)

    both_logger: typing.Any = both.logger
    assert both_logger is custom
    if bases[-1] is loguru.Logurud:
        assert [
            (record['message'], record['extra']) for record in records
        ] == [('value: 1', {'custom': 'yes'})]
    else:
        assert [
            (record.name, record.getMessage()) for record in caplog.records
        ] == [('python_utils_tests.custom_both', 'value: 1')]
        assert records == []


def _cooperative(bases: tuple[type, ...], method: str) -> typing.Any:
    """Return a class of ``bases`` whose ``method`` calls the inherited one.

    The override is built with ``type``, as the type checkers refuse two
    bases whose ``logger`` annotations differ, and calls ``super()`` with
    explicit arguments for the same reason.
    """
    holder: list[typing.Any] = []

    def override(cls: typing.Any, *args: object) -> None:
        owner: typing.Any = holder[0]
        # Two-argument `super`, called through a name from a nested function.
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(owner, cls)
        inherited: typing.Any = getattr(proxy, method)
        inherited(*args)

    both: type = type('Both', bases, {method: classmethod(override)})
    holder.append(both)
    return both


@pytest.mark.parametrize(
    ('order', 'kind'),
    [('Logged, Logurud', 'loguru'), ('Logurud, Logged', 'logging')],
)
@pytest.mark.parametrize(
    'method',
    ['debug', 'info', 'warning', 'error', 'critical', 'exception', 'log'],
)
@pytest.mark.parametrize('when', ['class', 'instance'])
def test_class_with_both_mixins_and_a_cooperative_override(
    records: list[typing.Any],
    caplog: pytest.LogCaptureFixture,
    order: str,
    kind: str,
    method: str,
    when: str,
) -> None:
    """Log through the last mixin from ``super()`` (PR85-R11-LOGGER-SUPER).

    A log method of the class itself that calls ``super()`` reached
    ``Logurud.info`` for ``(Logurud, Logged)``, whose logger is the one of
    ``logging``, and failed at ``target.opt``. In 4.2.2 the call reached
    ``LoggerBase.info`` with that logger. The ``Logurud`` methods now hand
    the call on to ``LoggerBase`` when ``Logged`` comes last, and the
    record names the caller of the override, as in 4.2.2.
    """
    mixins: dict[str, type] = {
        'Logged': logger_module.Logged,
        'Logurud': loguru.Logurud,
    }
    bases: tuple[type, ...] = tuple(mixins[part] for part in order.split(', '))
    both: typing.Any = _cooperative(bases, method)
    caplog.set_level(logging.DEBUG, logger=both.__module__)
    target: typing.Any = both() if when == 'instance' else both
    arguments: tuple[object, ...] = ('value: %s', 1)
    if method == 'log':
        arguments = (logging.INFO, *arguments)
    getattr(target, method)(*arguments)

    loguru_messages: list[str] = [record['message'] for record in records]
    logging_records: list[logging.LogRecord] = [
        record for record in caplog.records if record.name.endswith('Both')
    ]
    if kind == 'loguru':
        assert (loguru_messages, logging_records) == (['value: 1'], [])
    else:
        assert loguru_messages == []
        assert [record.getMessage() for record in logging_records] == [
            'value: 1'
        ]
        assert logging_records[0].funcName == 'override'


class _RefusingTemplate(str):
    """A brace template whose own ``format`` raises."""

    def format(self, *args: object, **kwargs: object) -> str:
        raise RuntimeError('format of the subclass')


@pytest.mark.parametrize(
    'keywords',
    [{'extra': {'tag': 2}}, {'exc_info': ValueError('spam')}],
    ids=['extra', 'exc_info'],
)
def test_logurud_formats_the_stored_brace_text(
    records: list[typing.Any], keywords: dict[str, typing.Any]
) -> None:
    """Hand loguru a plain copy of a brace template (PR85-R11-LOGGER-BRACE).

    A call that is translated, here for its ``extra`` or ``exc_info``,
    passed the ``str`` subclass itself to loguru, which called its
    ``format``. The stored text decided the style, so it is the stored
    text that loguru formats. A call that is forwarded unchanged still
    hands loguru the message as it is (B12).
    """

    class Child(loguru.Logurud):
        pass

    Child.info(_RefusingTemplate('value: {}'), 1, **keywords)
    (record,) = records
    assert record['message'] == 'value: 1'
    # `record['template']` came with loguru 0.8.0 (PR4-R3-08,
    # PR85-R12-TEST-LOGURU-TEMPLATE).
    if 'template' in record:
        assert record['template'] == 'value: {}'
        assert type(record['template']) is str
    if 'extra' in keywords:
        assert record['extra'] == {'tag': 2}


def test_logurud_forwards_a_brace_template_as_it_is(
    records: list[typing.Any],
) -> None:
    """Hand loguru the template itself when forwarding (B12).

    A call without ``extra`` or ``exc_info`` is forwarded unchanged, as in
    4.2.2, so loguru calls the ``format`` of a ``str`` subclass template,
    and its error propagates (PR85-R11-LOGGER-BRACE).
    """

    class Child(loguru.Logurud):
        pass

    with pytest.raises(RuntimeError, match='format of the subclass'):
        Child.info(_RefusingTemplate('value: {}'), 1)
    assert records == []


def _prefixing(base: type, method: str) -> typing.Any:
    """Return a subclass of ``base`` whose ``method`` prefixes the message.

    The override takes positional arguments only, as an override in 4.2.2
    could, and hands the call on through ``super()``.
    """
    holder: list[typing.Any] = []
    position: int = 1 if method == 'log' else 0

    def intermediate(cls: typing.Any, *args: typing.Any) -> None:
        changed: list[typing.Any] = list(args)
        changed[position] = 'prefix ' + changed[position]
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(holder[0], cls)
        getattr(proxy, method)(*changed)

    middle: type = type(
        'Intermediate', (base,), {method: classmethod(intermediate)}
    )
    holder.append(middle)
    return middle


@pytest.mark.parametrize(
    'method',
    ['debug', 'info', 'warning', 'error', 'critical', 'exception', 'log'],
)
@pytest.mark.parametrize('when', ['class', 'instance'])
def test_class_with_both_mixins_and_an_intervening_override(
    records: list[typing.Any],
    caplog: pytest.LogCaptureFixture,
    method: str,
    when: str,
) -> None:
    """Reach the next override after ``Logurud`` (PR85-R12-LOGGER-MRO).

    ``class Both(Logurud, Intermediate)``, with ``Intermediate(Logged)``,
    logs through `logging`. A ``super()`` call of an override of ``Both``
    reaches the ``Logurud`` method, which bound ``LoggerBase`` directly and
    skipped ``Intermediate``. In 4.2.2 ``Logurud`` had no such method and
    the call reached ``Intermediate``. The ``Logurud`` method now hands
    the call to the next class after it, with the arguments of the caller
    as they are, and the record names ``Intermediate``, the caller of
    ``LoggerBase``.
    """
    middle: typing.Any = _prefixing(logger_module.Logged, method)
    both: typing.Any = _cooperative((loguru.Logurud, middle), method)
    caplog.set_level(logging.DEBUG, logger=both.__module__)
    target: typing.Any = both() if when == 'instance' else both
    arguments: tuple[object, ...] = ('value: %s', 1)
    if method == 'log':
        arguments = (logging.INFO, *arguments)
    getattr(target, method)(*arguments)

    logging_records: list[logging.LogRecord] = [
        record for record in caplog.records if record.name.endswith('Both')
    ]
    assert records == []
    assert [record.getMessage() for record in logging_records] == [
        'prefix value: 1'
    ]
    assert logging_records[0].funcName == 'intermediate'


@pytest.mark.parametrize(
    ('keywords', 'expected'),
    [
        ({}, {}),
        (
            {'stacklevel': 1, 'stack_info': False},
            {'stacklevel': 1, 'stack_info': False},
        ),
        ({'extra': {'tag': 2}}, {'extra': {'tag': 2}}),
        ({'stacklevel': True}, {'stacklevel': True}),
    ],
    ids=['none', 'defaults', 'extra', 'bool level'],
)
def test_intervening_override_gets_the_keywords_of_the_caller(
    keywords: dict[str, typing.Any], expected: dict[str, typing.Any]
) -> None:
    """Pass on the keywords of the caller as they are (PR85-R12-LOGGER-MRO).

    A keyword that the caller passed with its default value is passed on
    as well, as 4.2.2 did, where the call reached the override directly
    (PR85-R13-LOGGER-KEYWORD-MESSAGE).
    """
    received: list[dict[str, typing.Any]] = []

    def intermediate(
        cls: type[typing.Any], /, *args: object, **kwargs: object
    ) -> None:
        received.append(kwargs)

    middle: type = type(
        'Intermediate',
        (logger_module.Logged,),
        {'info': classmethod(intermediate)},
    )
    both: typing.Any = _cooperative((loguru.Logurud, middle), 'info')
    info: typing.Any = vars(loguru.Logurud)['info']
    info.__get__(None, both)('value', **keywords)
    assert received == [expected]


def _refuse_class(self: object) -> type:
    """Refuse to tell the class, as a hostile ``__class__`` property."""
    raise RuntimeError('__class__ of a class attribute')


@pytest.mark.parametrize(
    ('claim', 'copied'),
    [
        (property(lambda self: classmethod), False),
        (property(_refuse_class), False),
    ],
    ids=['claims classmethod', 'raises'],
)
def test_scan_of_a_mixin_checks_the_type_of_its_attributes(
    claim: property, copied: bool
) -> None:
    """Judge a class attribute by its type while scanning (R13-C).

    The scan of a mixin with ``DefaultLogger`` among its bases asked
    ``isinstance``, which reads the ``__class__`` of the attribute, so an
    attribute that claims ``classmethod`` was copied as a method and one
    whose ``__class__`` raises failed the class statement. The type and
    its MRO decide now.
    """
    odd: typing.Any = type('_Odd', (), {'__class__': claim})()
    mixin: type = type('Mixin', (DefaultLogger,), {'info': odd})
    both: typing.Any = type('Both', (mixin, logger_module.Logged), {})
    assert ('info' in vars(both)) is copied


#: The arguments of a log call by keyword: the level and the message.
_KEYWORD_CALLS: dict[str, dict[str, object]] = {
    'debug': {'msg': 'ready'},
    'info': {'msg': 'ready'},
    'warning': {'msg': 'ready'},
    'error': {'msg': 'ready'},
    'critical': {'msg': 'ready'},
    'exception': {'msg': 'ready'},
    'log': {'level': logging.INFO, 'msg': 'ready'},
}


@pytest.mark.parametrize('method', sorted(_KEYWORD_CALLS))
@pytest.mark.parametrize('when', ['class', 'instance'])
def test_keyword_message_reaches_an_intervening_override(
    method: str, when: str
) -> None:
    """Hand on a message by keyword as it came.

    PR85-R13-LOGGER-KEYWORD-MESSAGE.

    ``Intermediate(Logged)`` takes its arguments by keyword only, and so
    does the override of ``Both(Logurud, Intermediate)``, which hands them
    on through ``super()``. In 4.2.2 ``Logurud`` had no log methods and the
    call reached ``Intermediate`` with those keywords. The ``Logurud``
    method bound the message and handed it on by position, which the
    override refuses with ``TypeError``.
    """
    received: list[dict[str, object]] = []
    holder: list[typing.Any] = []

    def intermediate(cls: type[typing.Any], /, **kwargs: object) -> None:
        received.append(kwargs)

    def override(cls: type[typing.Any], /, **kwargs: object) -> None:
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(holder[0], cls)
        getattr(proxy, method)(**kwargs)

    middle: type = type(
        'Intermediate',
        (logger_module.Logged,),
        {method: classmethod(intermediate)},
    )
    both: typing.Any = type(
        'Both', (loguru.Logurud, middle), {method: classmethod(override)}
    )
    holder.append(both)
    target: typing.Any = both() if when == 'instance' else both
    getattr(target, method)(**_KEYWORD_CALLS[method])
    assert received == [_KEYWORD_CALLS[method]]


class _Framework:
    """A framework base whose ``__init_subclass__`` skips ``super()``.

    It registers each subclass and does not call the hook of the next
    class, as a framework may.
    """

    registered: typing.ClassVar[list[type]] = []

    def __init_subclass__(cls, **kwargs: object) -> None:
        _Framework.registered.append(cls)


def _without_the_hook(bases: tuple[type, ...]) -> typing.Any:
    """Return a class of ``_Framework`` and ``bases``.

    The hook of ``DefaultLogger`` does not run for it.
    """
    made: typing.Any = type('App', (_Framework, *bases), {})
    assert made in _Framework.registered
    return made


@pytest.mark.parametrize(
    ('order', 'kind'),
    [('Logurud, Logged', 'logging'), ('Logged, Logurud', 'loguru')],
)
@pytest.mark.parametrize('when', ['before', 'after'])
@pytest.mark.parametrize('method', sorted(_KEYWORD_CALLS))
def test_class_whose_hook_is_bypassed_logs_through_the_last_mixin(
    records: list[typing.Any],
    caplog: pytest.LogCaptureFixture,
    order: str,
    kind: str,
    when: str,
    method: str,
) -> None:
    """Choose the backend from the MRO without the hook.

    PR85-R13-LOGGER-INIT-SUBCLASS.

    A base before the mixins whose ``__init_subclass__`` skips ``super()``
    keeps the hook of ``DefaultLogger`` from running, and the class took
    the backend of the first mixin from the marker it inherits. In 4.2.2
    the constructor of the last mixin set the logger. The backend, its
    logger and its methods now come from the MRO of the class on first
    use, before or after the first instance, for each log method. The
    traceback shows that the ``_log_kwargs`` of the backend ran.
    """
    names: dict[str, type] = {
        'Logged': logger_module.Logged,
        'Logurud': loguru.Logurud,
    }
    app: typing.Any = _without_the_hook(
        tuple(names[name] for name in order.split(', '))
    )
    if when == 'after':
        app()
    caplog.set_level(logging.DEBUG, logger=app.__module__)
    found_logger: object = app.logger
    level: tuple[int, ...] = (logging.ERROR,) if method == 'log' else ()
    getattr(app, method)(*level, 'value %s', 1, exc_info=ValueError('spam'))

    logging_records: list[logging.LogRecord] = [
        record for record in caplog.records if record.name.endswith('App')
    ]
    if kind == 'logging':
        assert isinstance(found_logger, logging.Logger)
        assert records == []
        assert [record.getMessage() for record in logging_records] == [
            'value 1'
        ]
        (record,) = logging_records
        assert record.funcName == (
            'test_class_whose_hook_is_bypassed_logs_through_the_last_mixin'
        )
        assert record.exc_info is not None
    else:
        assert not isinstance(found_logger, logging.Logger)
        assert logging_records == []
        assert [record['message'] for record in records] == ['value 1']
        assert records[0]['function'] == (
            'test_class_whose_hook_is_bypassed_logs_through_the_last_mixin'
        )
        assert records[0]['exception'] is not None


def test_subclass_of_a_class_whose_hook_is_bypassed() -> None:
    """Resolve a subclass by its own MRO (PR85-R13-LOGGER-INIT-SUBCLASS).

    The framework hook skips the hook of ``DefaultLogger`` for every
    subclass as well, and a subclass that adds ``Logged`` after a class
    with ``Logurud`` logs through `logging`.
    """
    app: typing.Any = _without_the_hook((loguru.Logurud,))
    sub: typing.Any = type('Sub', (app, logger_module.Logged), {})
    app_logger: object = app.logger
    sub_logger: object = sub.logger
    app_backend: type = backend(app)
    sub_backend: type = backend(sub)
    assert not isinstance(app_logger, logging.Logger)
    assert isinstance(sub_logger, logging.Logger)
    assert app_backend is loguru.Logurud
    assert sub_backend is logger_module.Logged


def test_class_whose_hook_is_bypassed_keeps_its_own_attributes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep an explicit logger and override (PR85-R13-LOGGER-INIT-SUBCLASS).

    Resolving the backend on first use takes the methods of the last
    mixin only where the class would find those of an earlier one. A
    ``logger`` and a log method that are assigned to the class stay.
    """
    own_logger: logging.Logger = logging.getLogger('own-logger-of-app')
    calls: list[tuple[object, ...]] = []
    holder: list[typing.Any] = []

    def override(cls: type[typing.Any], /, *args: object) -> None:
        calls.append(args)
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(holder[0], cls)
        proxy.info(*args)

    app: typing.Any = _without_the_hook((loguru.Logurud, logger_module.Logged))
    holder.append(app)
    app.logger = own_logger
    assigned: typing.Any = classmethod(override)
    app.info = assigned
    caplog.set_level(logging.DEBUG, logger='own-logger-of-app')
    app.info('value %s', 1)
    found_logger: object = app.logger
    assert found_logger is own_logger
    assert calls == [('value %s', 1)]
    assert [record.getMessage() for record in caplog.records] == ['value 1']
    assert caplog.records[0].funcName == 'override'


def test_instance_method_override_reaches_an_intervening_override() -> None:
    """Hand on through ``super()`` of an instance.

    PR85-R13-LOGGER-KEYWORD-MESSAGE.

    An override that is a plain method calls ``super()`` with the
    instance, so the ``Logurud`` method is looked up with the instance
    and the next class is found from it. A lookup without the class
    finds the same method.
    """
    received: list[dict[str, object]] = []
    holder: list[typing.Any] = []

    def intermediate(cls: type[typing.Any], /, **kwargs: object) -> None:
        received.append(kwargs)

    def override(self: typing.Any, /, **kwargs: object) -> None:
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(holder[0], self)
        proxy.info(**kwargs)

    middle: type = type(
        'Intermediate',
        (logger_module.Logged,),
        {'info': classmethod(intermediate)},
    )
    both: typing.Any = type(
        'Both', (loguru.Logurud, middle), {'info': override}
    )
    holder.append(both)
    instance: typing.Any = both()
    instance.info(msg='ready')
    vars(loguru.Logurud)['info'].__get__(instance)(msg='direct')
    assert received == [{'msg': 'ready'}, {'msg': 'direct'}]


#: The `loguru` level of the record of each log method.
_LOGURU_LEVELS: dict[str, str] = {
    'debug': 'DEBUG',
    'info': 'INFO',
    'warning': 'WARNING',
    'error': 'ERROR',
    'critical': 'CRITICAL',
    'exception': 'ERROR',
    'log': 'INFO',
}


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [(('value %s', 1), 'prefix value 1'), (('value',), 'prefix value')],
    ids=['translated', 'forwarded'],
)
@pytest.mark.parametrize('method', sorted(_LOGURU_LEVELS))
@pytest.mark.parametrize('when', ['class', 'instance'])
def test_override_below_logurud_runs_and_the_bottom_translates(
    records: list[typing.Any],
    arguments: tuple[object, ...],
    message: str,
    method: str,
    when: str,
) -> None:
    """Run an override after ``Logurud`` (PR85-R14-LOGGER-COOPERATIVE).

    ``class Both(Logurud, Intermediate)``, with ``Intermediate(LoggerBase)``,
    logs through `loguru`. In 4.2.2 ``Logurud`` had no log methods, so the
    call reached the override of ``Intermediate`` and then ``LoggerBase``.
    The ``Logurud`` method logged the call itself and skipped the
    override. Now the override runs, and ``LoggerBase`` translates the
    call once for `loguru`. The record names the override, both for a
    translated call and for one that `loguru` takes as it is.
    """
    middle: typing.Any = _prefixing(logger_module.LoggerBase, method)
    both: typing.Any = type('Both', (loguru.Logurud, middle), {})
    target: typing.Any = both() if when == 'instance' else both
    level: tuple[int, ...] = (logging.INFO,) if method == 'log' else ()
    getattr(target, method)(*level, *arguments)

    assert [record['message'] for record in records] == [message]
    (record,) = records
    assert record['function'] == 'intermediate'
    assert record['level'].name == _LOGURU_LEVELS[method]


def test_override_below_logurud_counts_the_exception_frames_once(
    records: list[typing.Any],
) -> None:
    """Add the frames of ``exception`` once (PR85-R14-LOGGER-COOPERATIVE).

    The ``stacklevel`` that ``_log_kwargs`` sees is the same through an
    override after ``Logurud`` as without one.
    """
    seen: list[int] = []

    def log_kwargs(
        cls: type[typing.Any],
        /,
        exc_info: object,
        stack_info: bool,
        stacklevel: int,
        extra: object,
    ) -> dict[str, typing.Any]:
        seen.append(stacklevel)
        return {}

    keywords: dict[str, object] = {'_log_kwargs': classmethod(log_kwargs)}
    middle: typing.Any = _prefixing(logger_module.LoggerBase, 'exception')
    both: typing.Any = type('Both', (loguru.Logurud, middle), keywords)
    alone: typing.Any = type('Alone', (loguru.Logurud,), keywords)
    both.exception('value')
    alone.exception('value')
    expected: int = 1 + int(sys.version_info < (3, 11))
    assert seen == [expected, expected]
    assert [record['message'] for record in records] == [
        'prefix value',
        'value',
    ]


def test_logger_base_without_a_backend_calls_its_logger_as_it_is() -> None:
    """Call the logger of a plain ``LoggerBase`` subclass as 4.2.2 did.

    A class without the backend marker of ``Logged`` or ``Logurud`` gets
    no translation (PR85-R14-LOGGER-COOPERATIVE).
    """
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def info(self: object, /, *args: object, **kwargs: object) -> None:
        calls.append((args, kwargs))

    recorder: object = type('Recorder', (), {'info': info})()
    plain: typing.Any = type(
        'Plain', (logger_module.LoggerBase,), {'logger': recorder}
    )
    plain.info('value %s', 1)
    assert calls == [
        (
            ('value %s', 1),
            {
                'exc_info': None,
                'stack_info': False,
                'stacklevel': 2,
                'extra': None,
            },
        )
    ]


def test_override_assigned_below_logurud_after_the_first_call(
    records: list[typing.Any],
) -> None:
    """See an override assigned later (PR85-R14-LOGGER-COOPERATIVE).

    The decision is kept per class and method resolution order, over live
    views of the namespaces, so an override that is assigned to a class
    after ``Logurud`` once the class has logged is still reached.
    """
    middle: typing.Any = type('Intermediate', (logger_module.LoggerBase,), {})
    both: typing.Any = type('Both', (loguru.Logurud, middle), {})

    def intermediate(cls: type[typing.Any], /, msg: str) -> None:
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(middle, cls)
        proxy.info('prefix ' + msg)

    both.info('first')
    assigned: typing.Any = classmethod(intermediate)
    middle.info = assigned
    both.info('second')
    assert [record['message'] for record in records] == [
        'first',
        'prefix second',
    ]


def test_subclass_of_a_mixed_class_reaches_its_own_override() -> None:
    """Follow the MRO of the subclass to the next override of a method.

    In ``class Child(Both, Other)``, with ``Both(Logurud, Mid)`` and
    ``Other(Mid)``, the MRO is ``Child, Both, Logurud, Other, Mid`` and
    4.2.2 reached ``Other.info``. The resolution of ``Both`` copied
    ``Mid.info`` onto ``Both``, and ``Child`` found that copy first. The
    copies of a class are known as such now, and the resolution of a
    subclass looks past them (PR85-R15-INHERITED-DISPATCH).
    """
    calls: list[tuple[str, object]] = []

    class Mid(logger_module.Logged):
        @classmethod
        def info(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Note the call as ``Mid``."""
            calls.append(('mid', msg))

    class Other(Mid):
        @classmethod
        def info(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Note the call as ``Other``."""
            calls.append(('other', msg))

    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, Mid), {})
    child_class: typing.Any = type('Child', (both_class, Other), {})
    both: typing.Any = both_class()
    child: typing.Any = child_class()
    both.info('both')
    child.info('ready')
    child_class.info('class')
    child_logger: object = child.logger
    assert calls == [('mid', 'both'), ('other', 'ready'), ('other', 'class')]
    assert type(child_logger) is logging.Logger


def _mid_and_other(calls: list[tuple[str, object]]) -> tuple[type, type]:
    """Return ``Mid(Logged)`` and ``Other(Mid)``, each noting its ``info``."""

    class Mid(logger_module.Logged):
        @classmethod
        def info(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Note the call as ``Mid``."""
            calls.append(('mid', msg))

    class Other(Mid):
        @classmethod
        def info(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Note the call as ``Other``."""
            calls.append(('other', msg))

    return Mid, Other


def test_cooperative_override_of_a_mixed_subclass_reaches_its_next() -> None:
    """Reach the next ``info`` of the subclass through ``super()``.

    ``Child(Both, Other)`` defines an ``info`` that calls
    ``super().info``. Its MRO is ``Child, Both, Logurud, Other, Mid``,
    and 4.2.2 reached ``Other.info``. The ``super()`` call found the copy
    of ``Mid.info`` that the resolution of ``Both`` assigned to ``Both``
    and ran that. A copy is resolved for the class that it is reached
    through now (PR85-R20-LOGGER-COPIED-SUPER).
    """
    calls: list[tuple[str, object]] = []
    mid, other = _mid_and_other(calls)

    def info(
        cls: typing.Any, /, msg: object, *args: object, **kwargs: object
    ) -> None:
        calls.append(('child', msg))
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(child_class, cls)
        proxy.info(msg, *args, **kwargs)

    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    child_class: typing.Any = type(
        'Child', (both_class, other), {'info': classmethod(info)}
    )
    both_class.info('both')
    child_class.info('class')
    child_class().info('instance')
    assert calls == [
        ('mid', 'both'),
        ('child', 'class'),
        ('other', 'class'),
        ('child', 'instance'),
        ('other', 'instance'),
    ]


class _SkipsTheHook:
    """A base whose ``__init_subclass__`` does not call ``super()``."""

    def __init_subclass__(cls, **kwargs: object) -> None:
        """Do nothing, so the hooks of the later bases do not run."""


def test_unresolved_mixed_subclass_reaches_its_own_override() -> None:
    """Reach ``Other.info`` from a subclass that skipped the subclass hook.

    ``Child(Skip, Both, Other)`` is not resolved when it is made, as
    ``Skip.__init_subclass__`` does not call ``super()``. Its lookup of
    ``info`` found the copy of ``Mid.info`` on ``Both``, where 4.2.2
    reached ``Other.info``. The copy resolves the class that it is
    reached through first (PR85-R20-LOGGER-COPIED-SUPER).
    """
    calls: list[tuple[str, object]] = []
    mid, other = _mid_and_other(calls)
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    child_class: typing.Any = type(
        'Child', (_SkipsTheHook, both_class, other), {}
    )
    child_class.info('first')
    child_class.info('second')
    child_class().info('instance')
    assert calls == [
        ('other', 'first'),
        ('other', 'second'),
        ('other', 'instance'),
    ]


class _NotedCall:
    """A log method without a ``__get__``, which a lookup gives as it is."""

    def __init__(self, name: str, calls: list[tuple[str, object]]) -> None:
        """Note calls under ``name`` in ``calls``."""
        self.name: str = name
        self.calls: list[tuple[str, object]] = calls

    def __call__(self, msg: object, *args: object, **kwargs: object) -> None:
        """Note the call."""
        self.calls.append((self.name, msg))


def test_copied_log_attribute_without_get_is_given_as_it_is() -> None:
    """Give a copied ``info`` that is no descriptor as the class holds it.

    The copy of ``Both`` and the one of an unresolved subclass reach it
    unbound, as Python gives such an attribute
    (PR85-R20-LOGGER-COPIED-SUPER).
    """
    calls: list[tuple[str, object]] = []
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _NotedCall('mid', calls)}
    )
    other: typing.Any = type(
        'Other', (mid,), {'info': _NotedCall('other', calls)}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    child_class: typing.Any = type(
        'Child', (_SkipsTheHook, both_class, other), {}
    )
    both_class.info('both')
    child_class.info('child')
    assert calls == [('mid', 'both'), ('other', 'child')]


def test_copied_log_property_keeps_its_setter_and_deleter() -> None:
    """Assign and delete an ``info`` property through a mixed class.

    ``Both(Logurud, Mid)`` gets the ``info`` property of ``Mid`` copied
    onto it. 4.2.2 ran the setter and the deleter of the property for an
    instance of ``Both``. A copy that only binds stores the value in the
    instance dictionary instead, where the next read does not find it
    through the property (PR85-R21-LOGGER-DATA-DESCRIPTOR).
    """
    calls: list[tuple[str, object]] = []

    def read(self: object) -> object:
        calls.append(('get', None))
        return vars(self).get('stored', 'mid')

    def write(self: object, value: object) -> None:
        calls.append(('set', value))
        vars(self)['stored'] = value

    def delete(self: object) -> None:
        calls.append(('delete', None))
        del vars(self)['stored']

    # Built by `type`, as the type checkers reject a property for a method.
    mid: typing.Any = type(
        'Mid',
        (logger_module.Logged,),
        {'info': property(read, write, delete)},
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    both: typing.Any = both_class()
    both.info = 'spam'
    stored: object = both.info
    assert stored == 'spam'
    del both.info
    restored: object = both.info
    assert restored == 'mid'
    assert calls == [
        ('set', 'spam'),
        ('get', None),
        ('delete', None),
        ('get', None),
    ]
    assert vars(both) == {}


def _noted_property(tag: str, calls: list[tuple[str, object]]) -> property:
    """Return a property that notes its reads, assignments and deletions."""

    def read(self: object) -> object:
        calls.append((tag, 'get'))
        return vars(self).get('stored', tag)

    def write(self: object, value: object) -> None:
        calls.append((tag, value))
        vars(self)['stored'] = value

    def delete(self: object) -> None:
        calls.append((tag, 'delete'))
        del vars(self)['stored']

    return property(read, write, delete)


class _SetOnly:
    """A data descriptor with a ``__set__`` and no ``__delete__``."""

    def __get__(self, instance: object, owner: object = None) -> str:
        """Give a fixed text."""
        return 'set only'

    def __set__(self, instance: object, value: object) -> None:
        """Take the value and keep nothing."""


def test_copied_log_property_is_the_one_of_the_subclass() -> None:
    """Reach the property that the subclass finds, as in 4.2.2.

    ``Child(Both, Other)`` reads the property of ``Other`` through
    ``super()``, and an instance of a subclass that is not resolved yet
    assigns and deletes through it. An ``info`` of ``Other`` that is no
    data descriptor leaves the value to the instance dictionary, and a
    descriptor without a ``__delete__`` refuses the deletion
    (PR85-R21-LOGGER-DATA-DESCRIPTOR).
    """
    calls: list[tuple[str, object]] = []
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _noted_property('mid', calls)}
    )
    other: typing.Any = type(
        'Other', (mid,), {'info': _noted_property('other', calls)}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})

    def read(self: object) -> object:
        calls.append(('child', 'get'))
        make_proxy: typing.Any = super
        return make_proxy(child_class, self).info

    child_class: typing.Any = type(
        'Child', (both_class, other), {'info': property(read)}
    )
    reached: object = child_class().info
    assert reached == 'other'
    late_class: typing.Any = type(
        'Late', (_SkipsTheHook, both_class, other), {}
    )
    late: typing.Any = object.__new__(late_class)
    late.info = 'spam'
    late_stored: object = late.info
    assert late_stored == 'spam'
    del late.info
    assert calls == [
        ('child', 'get'),
        ('other', 'get'),
        ('other', 'spam'),
        ('other', 'get'),
        ('other', 'delete'),
    ]

    plain: typing.Any = type('Plain', (mid,), {'info': _NotedCall('', [])})
    for name in ('Set', 'Delete'):
        unresolved: typing.Any = object.__new__(
            type(name, (_SkipsTheHook, both_class, plain), {})
        )
        if name == 'Set':
            unresolved.info = 'eggs'
            assert vars(unresolved) == {'info': 'eggs'}
        else:
            with pytest.raises(AttributeError):
                del unresolved.info

    set_only: typing.Any = type(
        'Both', (loguru.Logurud, type('Mid', (mid,), {'info': _SetOnly()})), {}
    )()
    set_only.info = 'ham'
    kept: object = set_only.info
    assert kept == 'set only'
    with pytest.raises(AttributeError):
        del set_only.info


class _BoundHooks:
    """A descriptor whose ``__set__`` and ``__delete__`` are bound kinds."""

    calls: typing.ClassVar[list[tuple[str, object]]] = []

    def __get__(self, instance: object, owner: object = None) -> object:
        """Give the stored value, or a fixed text."""
        if instance is None:
            return self
        return vars(instance).get('hooked', 'hooks')

    @staticmethod
    def __set__(instance: object, value: object) -> None:
        """Note and store the value, without the descriptor."""
        _BoundHooks.calls.append(('set', value))
        vars(instance)['hooked'] = value

    @classmethod
    def __delete__(cls, instance: object) -> None:
        """Note the deletion with the class, without the descriptor."""
        cls.calls.append(('delete', cls.__name__))
        vars(instance).pop('hooked', None)


def test_copied_log_descriptor_binds_its_special_methods() -> None:
    """Bind ``__set__`` and ``__delete__`` through their own type.

    Python binds the special method of a descriptor before calling it, so
    a ``staticmethod`` ``__set__`` gets the instance and the value and a
    ``classmethod`` ``__delete__`` the class and the instance, as in 4.2.2
    (PR85-R22-LOGGER-DESCRIPTOR-BINDING).
    """
    _BoundHooks.calls = []
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _BoundHooks()}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    both: typing.Any = both_class()
    both.info = 'spam'
    stored: object = both.info
    del both.info
    restored: object = both.info
    assert (stored, restored) == ('spam', 'hooks')
    assert _BoundHooks.calls == [('set', 'spam'), ('delete', '_BoundHooks')]


class _SetsTheDictionary:
    """A data descriptor without ``__get__`` that stores in the instance."""

    def __set__(self, instance: object, value: object) -> None:
        """Store a text in the instance dictionary, refuse anything else."""
        if not isinstance(value, str):
            raise TypeError(value)
        vars(instance)['info'] = value


def test_copied_log_descriptor_without_get_reads_the_instance() -> None:
    """Read the instance dictionary before a descriptor without ``__get__``.

    Python gives the value of the instance dictionary for such a data
    descriptor, and the descriptor itself when there is none, as in 4.2.2
    (PR85-R22-LOGGER-DESCRIPTOR-READ-PRECEDENCE).
    """
    descriptor: _SetsTheDictionary = _SetsTheDictionary()
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': descriptor}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both: typing.Any = type('Both', (loguru.Logurud, mid), {})()
    before: object = both.info
    both.info = 'spam'
    after: object = both.info
    assert (before, after) == (descriptor, 'spam')
    with pytest.raises(TypeError):
        both.info = 1
    with pytest.raises(AttributeError):
        del both.info


class _SetIsNone:
    """A descriptor whose ``__set__`` is set to ``None``."""

    __set__ = None

    def __get__(self, instance: object, owner: object = None) -> str:
        """Give a fixed text."""
        return 'none set'


class _GetIsNone:
    """A data descriptor whose ``__get__`` is set to ``None``."""

    __get__ = None

    def __set__(self, instance: object, value: object) -> None:
        """Take the value and keep nothing."""


class _StaticGet:
    """A data descriptor whose ``__get__`` is a ``staticmethod``."""

    @staticmethod
    def __get__(instance: object, owner: object = None) -> str:
        """Give a fixed text, which Python never reaches."""
        return 'static get'

    def __set__(self, instance: object, value: object) -> None:
        """Take the value and keep nothing."""


class _ClassGet:
    """A data descriptor whose ``__get__`` is a ``classmethod``."""

    @classmethod
    def __get__(cls, *arguments: object) -> str:
        """Give a fixed text, when the interpreter binds the method."""
        return 'class get'

    def __set__(self, instance: object, value: object) -> None:
        """Take the value and keep nothing."""


def _observed(action: typing.Callable[[], object]) -> object:
    """Return what ``action`` returns, or the type of what it raises."""
    try:
        return action()
    except (AttributeError, TypeError) as error:
        return type(error)


def _uses_of(instance: typing.Any) -> list[object]:
    """Read ``info`` on the class, read, assign and delete it on ``instance``.

    The class gives its descriptor as a fixed text, so the two results
    compare.
    """
    kind: typing.Any = instance.__class__
    return [
        _observed(lambda: str(kind.info).split(' object at')[0]),
        _observed(lambda: instance.info),
        _observed(lambda: setattr(instance, 'info', 'ham')),
        _observed(lambda: delattr(instance, 'info')),
    ]


@pytest.mark.parametrize(
    'kind',
    [_SetIsNone, _GetIsNone, _StaticGet, _ClassGet],
    ids=['set None', 'get None', 'static get', 'class get'],
)
def test_copied_log_descriptor_calls_its_methods_as_python_does(
    kind: type,
) -> None:
    """Use a copied descriptor as Python uses it on a plain class.

    Python calls a ``__set__`` or ``__get__`` set to ``None``, which
    raises ``TypeError``, and refuses a missing ``__delete__`` with
    ``AttributeError``. CPython calls the ``__get__`` of the type with
    the descriptor first, without binding it, and PyPy binds it, so a
    ``staticmethod`` or ``classmethod`` ``__get__`` gives what the
    interpreter gives for a class that holds the descriptor itself, as in
    4.2.2 (PR85-R22-LOGGER-DESCRIPTOR-BINDING).
    """
    plain: object = type('Plain', (), {'info': kind()})()
    mid: typing.Any = type('Mid', (logger_module.Logged,), {'info': kind()})
    # Built by `type`, as the type checkers reject the mixed bases.
    both: object = type('Both', (loguru.Logurud, mid), {})()
    # Bound first, as the uses assign and delete
    # (PR85-R24-DESCRIPTOR-ASSERT-OPERATIONS).
    used: list[object] = _uses_of(both)
    expected: list[object] = _uses_of(plain)
    assert used == expected


_refused: list[str] = []


def _refuse(self: object, *arguments: object) -> typing.NoReturn:
    """Note a call of ``get`` and refuse it."""
    _refused.append('get')
    raise LookupError(arguments)


#: A ``dict`` whose ``get`` notes the call and raises ``LookupError``.
#: Built by `type`, as the type checkers reject an override of ``get``
#: with another signature.
_RefusingDict: type[dict[str, object]] = type(
    '_RefusingDict', (dict,), {'get': _refuse}
)


def test_copied_log_descriptor_reads_the_dictionary_as_python_does() -> None:
    """Read the instance dictionary without its ``get``.

    An instance can be given a ``dict`` subclass as its ``__dict__``.
    Python reads the entry for a data descriptor without ``__get__``
    without calling a ``get`` of that subclass, as in 4.2.2
    (PR85-R24-INSTANCE-DICT-GET-HOOK).
    """
    _refused.clear()
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _SetsTheDictionary()}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both: typing.Any = type('Both', (loguru.Logurud, mid), {})()
    both.__dict__ = _RefusingDict()
    both.info = 'spam'
    found: object = both.info
    assert found == 'spam'
    assert _refused == []


def test_unresolved_subclass_reads_its_instance_before_a_callable() -> None:
    """Read the value that an unresolved subclass stored for ``info``.

    The ``info`` of ``Plain`` is no data descriptor, so Python reads the
    instance dictionary first, as in 4.2.2
    (PR85-R22-LOGGER-DESCRIPTOR-READ-PRECEDENCE).
    """
    calls: list[tuple[str, object]] = []
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _noted_property('mid', calls)}
    )
    plain: typing.Any = type('Plain', (mid,), {'info': _NotedCall('', [])})
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    unresolved: typing.Any = object.__new__(
        type('Set', (_SkipsTheHook, both_class, plain), {})
    )
    before: object = unresolved.info
    unresolved.info = 'eggs'
    after: object = unresolved.info
    assert (type(before), after) == (_NotedCall, 'eggs')
    assert calls == []


def test_super_reaches_the_callable_of_the_subclass() -> None:
    """Reach ``Other.info`` through ``super()`` when it has no ``__get__``.

    (PR85-R23-LOGGER-DESCRIPTOR-MRO)
    """
    calls: list[tuple[str, object]] = []
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _NotedCall('mid', calls)}
    )
    other: typing.Any = type(
        'Other', (mid,), {'info': _NotedCall('other', calls)}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})

    def reach(self: object) -> object:
        make_proxy: typing.Any = super
        return make_proxy(child_class, self).info

    child_class: typing.Any = type(
        'Child', (both_class, other), {'reach': property(reach)}
    )
    child: typing.Any = child_class()
    child.reach('via super')
    assert calls == [('other', 'via super')]


def _shadowed_info(case: str, skip: bool) -> typing.Any:
    """Return a ``Child`` whose ``info`` after a copy is a plain method.

    ``Mid.info`` is a property, which ``Both(Logurud, Mid)`` gets a data
    copy of. For ``shadow`` the next ``info`` of ``Child(Both, Other)`` is
    the method of ``Other(Mid)``. For ``between`` it is the method of
    ``X(Logurud)``, which sits between ``Both`` and ``Logurud`` in the order
    of ``Child(Both, X)``. With ``skip`` the class is not resolved when it
    is made.
    """
    mid: typing.Any = type(
        'Mid', (logger_module.Logged,), {'info': _noted_property('mid', [])}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})

    def info(self: object, msg: object) -> object:
        return (case, msg)

    after: type = (
        type('Other', (mid,), {'info': info})
        if case == 'shadow'
        else type('X', (loguru.Logurud,), {'info': info})
    )
    bases: tuple[type, ...] = (both_class, after)
    if skip:
        bases = (_SkipsTheHook, *bases)
    return type('Child', bases, {})


@pytest.mark.parametrize('super_first', [False, True], ids=['direct', 'super'])
@pytest.mark.parametrize('skip', [False, True], ids=['resolved', 'unresolved'])
@pytest.mark.parametrize('case', ['shadow', 'between'])
def test_super_read_after_the_instance_shadows_the_name(
    case: str, skip: bool, super_first: bool
) -> None:
    """Read ``info`` directly and through ``super()`` on one instance.

    The instance dictionary holds ``info``. A direct read gives that
    value, as in 4.2.2. A ``super()`` read gives it as well, which is the
    documented limit of the copy on ``Both``: ``super()`` and a direct
    read reach the copy in the same way, so it cannot tell them apart.
    4.2.2 gave the method of the class after ``Both`` instead, bound
    (PR85-R24-SUPER-INSTANCE-SHADOW).
    """
    child_class: typing.Any = _shadowed_info(case, skip)
    child: typing.Any = object.__new__(child_class) if skip else child_class()
    vars(child)['info'] = 'replacement'
    make_proxy: typing.Any = super
    reads: list[object] = []
    for through_super in (super_first, not super_first, super_first):
        found: typing.Any = (
            make_proxy(child_class, child).info
            if through_super
            else child.info
        )
        reads.append(found('spam') if callable(found) else found)
    # The documented limit: 4.2.2 gave `(case, 'spam')` for each
    # `super()` read.
    assert reads == ['replacement'] * 3


@pytest.mark.parametrize('case', ['shadow', 'between'])
def test_super_read_after_the_class_is_resolved_again(case: str) -> None:
    """Read ``info`` through ``super()`` after the class is resolved again.

    New bases, even the same ones, give the class a new order, so the next
    use resolves it again. The ``super()`` read gives the value of the
    instance, the documented limit, where 4.2.2 gave the method of the
    class after ``Both`` (PR85-R24-SUPER-INSTANCE-SHADOW).
    """
    child_class: typing.Any = _shadowed_info(case, skip=False)
    bases: tuple[type, ...] = tuple(child_class.__bases__)
    child_class.__bases__ = bases
    child: typing.Any = child_class()
    vars(child)['info'] = 'replacement'
    make_proxy: typing.Any = super
    through_super: object = make_proxy(child_class, child).info
    direct: object = child.info
    # The documented limit: 4.2.2 gave the method for the `super()` read.
    assert (through_super, direct) == ('replacement', 'replacement')


def test_super_read_past_a_class_with_its_own_info() -> None:
    """Read ``info`` past a subclass that defines it itself.

    ``GrandChild(Own)`` finds the ``info`` of ``Own`` itself. A
    ``super()`` read past ``Own`` reaches the entry of the resolved
    ``Child``, which is no data descriptor and gives the method of
    ``Other``, bound, as in 4.2.2 (PR85-R24-SUPER-INSTANCE-SHADOW).
    """
    child_class: typing.Any = _shadowed_info('shadow', skip=False)

    def info(self: object, msg: object) -> object:
        return ('child', msg)

    own_class: typing.Any = type('Own', (child_class,), {'info': info})
    grandchild_class: typing.Any = type('GrandChild', (own_class,), {})
    grandchild: typing.Any = grandchild_class()
    vars(grandchild)['info'] = 'replacement'
    make_proxy: typing.Any = super
    reads: list[object] = [
        grandchild.info,
        make_proxy(grandchild_class, grandchild).info('spam'),
        make_proxy(own_class, grandchild).info('spam'),
    ]
    assert reads == ['replacement', ('child', 'spam'), ('shadow', 'spam')]


def test_super_read_compares_no_key_of_a_subclass_of_str() -> None:
    """Read through ``super()`` without comparing a colliding key.

    ``Child`` holds a key of a ``str`` subclass with the hash of ``info``,
    whose ``__eq__`` a lookup by name would run. The ``super()`` read past
    ``Child`` does not read its namespace, as in 4.2.2. It gives the value
    of the instance, the documented limit, where 4.2.2 gave the method of
    ``Other`` (PR85-R24-SUPER-INSTANCE-SHADOW).
    """
    calls: list[str] = []
    base: typing.Any = _shadowed_info('shadow', skip=False)
    child_class: typing.Any = colliding.make_class(
        'Child', (base,), {}, 'info', calls
    )
    child: typing.Any = child_class()
    vars(child)['info'] = 'replacement'
    make_proxy: typing.Any = super
    found: object = make_proxy(base, child).info
    # The documented limit: 4.2.2 gave the method of `Other`.
    assert found == 'replacement'
    assert calls == []


def test_unresolved_subclass_reaches_its_attribute_without_get() -> None:
    """Give an unresolved subclass the ``info`` of its own order.

    ``Both`` holds a copy of the ``info`` classmethod of ``Mid``, and the
    next ``info`` in the order of an unresolved ``Child`` is an object of
    ``Other`` without a ``__get__``, which Python gives unbound, as in
    4.2.2 (PR85-R20-LOGGER-COPIED-SUPER).
    """
    calls: list[tuple[str, object]] = []
    mid, _ = _mid_and_other(calls)
    other: typing.Any = type(
        'Other', (mid,), {'info': _NotedCall('other', calls)}
    )
    # Built by `type`, as the type checkers reject the mixed bases.
    both_class: typing.Any = type('Both', (loguru.Logurud, mid), {})
    child_class: typing.Any = type(
        'Child', (_SkipsTheHook, both_class, other), {}
    )
    both_class.info('both')
    child_class.info('child')
    assert calls == [('mid', 'both'), ('other', 'child')]


def test_new_bases_drop_the_copies_that_are_not_needed() -> None:
    """Remove the methods of an earlier resolution with the bases changed.

    ``Flip(Logurud, Mid)`` gets the ``info`` of ``Mid`` copied onto it,
    which a later ``Flip.__bases__ = (Logged, Logurud)`` makes wrong: the
    class now logs through ``loguru``, and its ``info`` is the one of
    ``Logurud`` again once the class is resolved for its new order
    (PR85-R15-INHERITED-DISPATCH).
    """

    class Mid(logger_module.Logged):
        @classmethod
        def info(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Take the call and log nothing."""

    # Built by `type`, as the type checkers reject the mixed bases.
    flip: typing.Any = type('Flip', (loguru.Logurud, Mid), {})
    flip_class: type = flip
    copied: typing.Any = vars(flip_class)['info']
    assert copied.method is vars(Mid)['info']
    flip.__bases__ = (logger_module.Logged, loguru.Logurud)
    resolved: type = backend(flip_class)
    assert resolved is loguru.Logurud
    assert 'info' not in vars(flip_class)
    factory: object = vars(flip_class)['_create_logger']
    assert factory is vars(loguru.Logurud)['_create_logger']


@pytest.mark.parametrize(
    ('name', 'arguments'),
    [
        ('debug', ()),
        ('info', ()),
        ('warning', ()),
        ('error', ()),
        ('critical', ()),
        ('exception', ()),
        ('log', (20,)),
    ],
)
@pytest.mark.parametrize('extra', [None, {'spam': 'eggs'}])
def test_logurud_subclass_emit_gets_the_arguments_it_always_got(
    messages: list[str],
    name: str,
    arguments: tuple[int, ...],
    extra: dict[str, str] | None,
) -> None:
    """Call the ``_emit`` of a subclass with its nine arguments.

    The log methods pass the base ``_emit`` a flag that says the record was
    already checked. A subclass that overrides ``_emit`` with the arguments
    it was always called with gets those, every call, as before the flag
    was added, and its record reaches the sink.
    """
    calls: list[str] = []

    class Spam(loguru.Logurud):
        @classmethod
        def _emit(
            cls,
            target: typing.Any,
            method: typing.Any,
            level: typing.Any,
            msg: object,
            args: tuple[object, ...],
            exc_info: typing.Any,
            pairs: typing.Any,
            keywords: dict[str, typing.Any],
            depth: int,
        ) -> None:
            calls.append(typing.cast(str, msg))
            super()._emit(  # pyright: ignore[reportPrivateUsage]
                target,
                method,
                level,
                msg,
                args,
                exc_info,
                pairs,
                keywords,
                depth + 1,
            )

    getattr(Spam, name)(*arguments, 'bacon %s', 'eggs', extra=extra)
    assert calls == ['bacon %s']
    assert messages[-1].startswith('bacon eggs')


def test_logurud_compares_a_severity_of_its_own_in_emit() -> None:
    """Compare a severity of an ``int`` subclass where 5.0 compared it.

    The log methods check for a record that `loguru` would drop only when
    both levels are plain ``int``. Any other severity is compared in
    ``_emit``, so its ``__lt__`` runs in the same frame as before.
    """
    callers: list[str] = []

    class Severity(int):
        def __lt__(self, other: object) -> bool:
            frame: typing.Any = inspect.currentframe()
            callers.append(frame.f_back.f_back.f_code.co_name)
            return int.__lt__(self, typing.cast(int, other))

    independent: typing.Any = _independent_logger()
    independent.level('PYTHON_UTILS_OWN_SEVERITY', no=Severity(25))

    class MyClass(loguru.Logurud):
        logger = independent.opt(depth=1)

    collected: list[str] = []
    independent.add(collected.append, format='{message}', level=0)
    callers.clear()
    my_class: typing.Any = MyClass
    my_class.log('PYTHON_UTILS_OWN_SEVERITY', '%s', 'spam')
    assert callers[0] == '_emit'
    assert collected == ['spam\n']


def test_logurud_sink_check_leaves_a_logger_without_a_core_to_emit() -> None:
    """Leave a logger whose private state is missing to the full path.

    The check for a ``loguru`` without any sink reads a private attribute,
    so a logger of the class of ``loguru.logger`` without it counts as one
    that has sinks, and ``_emit`` decides.
    """
    dropped: typing.Any = vars(loguru)['_dropped']
    bare: object = object.__new__(type(loguru_lib.logger))
    assert dropped(bare, 'INFO', None, {}) is False


def test_logurud_subclass_emit_that_adds_a_sink_gets_the_call() -> None:
    """Call an ``_emit`` of a subclass even when `loguru` has no sink yet.

    The early drop of a call without any sink is only for the ``_emit`` of
    ``Logurud`` itself, so an override that adds a sink first still sees
    and delivers the record.
    """
    independent: typing.Any = _independent_logger()
    collected: list[str] = []

    class Spam(loguru.Logurud):
        logger = independent.opt(depth=1)

        @classmethod
        def _emit(cls, *arguments: typing.Any, **keywords: typing.Any) -> None:
            if not collected:
                independent.add(collected.append, format='{message}')
            super()._emit(*arguments, **keywords)

    spam: typing.Any = Spam
    spam.info('%s', 'eggs')
    assert collected == ['eggs\n']


class _FlakyHandlers(dict[object, object]):
    """Sinks whose first truth test raises ``KeyError``."""

    raised: bool = False

    def __bool__(self) -> bool:
        if not self.raised:
            self.raised = True
            raise KeyError('flaky')
        return len(self) > 0


def test_logurud_leaves_sinks_of_another_type_to_emit() -> None:
    """Test only the plain ``dict`` of sinks before ``_emit``.

    ``_emit`` treats an error of that check as a call to deliver, as
    before, so sinks of another type are not tested early.
    """
    independent: typing.Any = _independent_logger()
    collected: list[str] = []
    independent.add(collected.append, format='{message}')
    core: typing.Any = independent._core
    core.handlers = _FlakyHandlers(core.handlers)

    class Spam(loguru.Logurud):
        logger = independent.opt(depth=1)

    spam: typing.Any = Spam
    spam.info('%s', 'eggs')
    assert collected == ['eggs\n']


def test_logurud_binds_extra_as_it_was_before_the_level_check() -> None:
    """Bind the ``extra`` values that were checked, whatever runs later.

    The values are taken before the level is compared, so a severity whose
    comparison changes the entries does not change what is bound.
    """
    independent: typing.Any = _independent_logger()
    held: list[typing.Any] = []

    class Severity(int):
        def __lt__(self, other: object) -> bool:
            if held:
                held[0][0] = ('bacon', 'replaced')
            return int.__lt__(self, typing.cast(int, other))

    independent.level('PYTHON_UTILS_SWAPPING_SEVERITY', no=Severity(25))
    collected: list[str] = []
    independent.add(collected.append, format='{extra[bacon]}', level=0)

    class Spam(loguru.Logurud):
        logger = independent.opt(depth=1)

        @classmethod
        def _emit(cls, *arguments: typing.Any, **keywords: typing.Any) -> None:
            held.append(arguments[6])
            super()._emit(*arguments, **keywords)

    spam: typing.Any = Spam
    spam.log(
        'PYTHON_UTILS_SWAPPING_SEVERITY',
        '%s',
        'eggs',
        extra={'bacon': 'original'},
    )
    assert collected == ['original\n']


#: The error of a key of ``extra`` that ``bind`` cannot take.
RESERVED_KEY_ERROR: str = (
    "extra key '_Logger__self' is the name of a parameter of the loguru "
    'bind method and cannot be bound'
)


def _sinks(sink: str, collected: list[str]) -> typing.Any:
    """Return a logger with a core of its own and the sinks ``sink`` names.

    ``none`` has no sink, ``drop`` one above every standard level, which
    `loguru` drops every record of unseen, and ``take`` one that takes
    every record into ``collected``.
    """
    independent: typing.Any = _independent_logger()
    if sink != 'none':
        level: int = 60 if sink == 'drop' else 0
        independent.add(collected.append, format='{message}', level=level)
    return independent.opt(depth=1)


@pytest.mark.parametrize('kind', [dict, collections.OrderedDict])
@pytest.mark.parametrize('sink', ['none', 'drop', 'take'])
@pytest.mark.parametrize(('method', 'leading'), _EXTRA_METHODS)
def test_logurud_reserved_extra_key_raises_the_bind_error(
    kind: type[dict[str, object]],
    sink: str,
    method: str,
    leading: tuple[object, ...],
) -> None:
    """Raise the error of ``bind`` whether or not `loguru` takes the call.

    A dropped call checks a plain ``dict`` before ``_emit``, and any other
    mapping as ``_emit`` checked it, so the error and its text are those
    of 5.0.0 for every sink.
    """
    collected: list[str] = []

    class Spam(loguru.Logurud):
        logger = _sinks(sink, collected)

    extra: dict[str, object] = kind([('_Logger__self', 1)])
    log: typing.Any = getattr(Spam, method)
    with pytest.raises(TypeError, match=re.escape(RESERVED_KEY_ERROR)):
        log(*leading, 'x %s', 1, extra=extra)
    assert collected == []


@pytest.mark.parametrize('kind', [dict, collections.OrderedDict])
@pytest.mark.parametrize(
    ('sink', 'expected'), [('none', []), ('drop', []), ('take', ['x 1'])]
)
@pytest.mark.parametrize(('method', 'leading'), _EXTRA_METHODS)
def test_logurud_valid_extra_logs_only_what_loguru_takes(
    kind: type[dict[str, object]],
    sink: str,
    expected: list[str],
    method: str,
    leading: tuple[object, ...],
) -> None:
    """Log a call with a valid ``extra`` only when a sink takes it.

    A dropped call makes the checks of ``extra`` and then returns, and
    nothing of the message is converted.
    """
    collected: list[str] = []

    class Spam(loguru.Logurud):
        logger = _sinks(sink, collected)

    extra: dict[str, object] = kind([('spam', 1)])
    log: typing.Any = getattr(Spam, method)
    log(*leading, 'x %s', 1, extra=extra)
    # `exception` outside an `except` block adds a line of its own.
    assert [text.split('\n')[0] for text in collected] == expected


def test_logurud_formats_a_single_mapping_of_another_type(
    messages: list[str],
) -> None:
    """Take a single non-``dict`` mapping as the ``%`` operand itself."""

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass
    my_class.info('%(spam)s', types.MappingProxyType({'spam': 1}))
    assert messages == ['1\n']


@pytest.mark.parametrize(('method', 'leading'), _EXTRA_METHODS)
def test_logurud_logging_logger_in_the_class_body_raises_as_before(
    method: str,
    leading: tuple[object, ...],
) -> None:
    """Leave a logger of another class to ``opt``, which it lacks.

    Only a logger of the exact class of ``loguru.logger`` is checked for
    its sinks, so a `logging` logger fails at ``opt`` as in 5.0.0.
    """
    # Built with `type`, as the annotation of `Logurud.logger` refuses a
    # `logging` logger.
    spam: typing.Any = type(
        'Spam',
        (loguru.Logurud,),
        {'logger': logging.getLogger('python_utils_tests.not_loguru')},
    )
    log: typing.Any = getattr(spam, method)
    with pytest.raises(AttributeError, match='opt'):
        log(*leading, 'x %s', 1)


@pytest.mark.parametrize('sink', ['none', 'drop'])
def test_logurud_super_emit_drops_what_loguru_drops(sink: str) -> None:
    """Drop a call in ``_emit`` reached from an override of a subclass.

    The log methods hand every call to an ``_emit`` of a subclass, so the
    ``_emit`` of ``Logurud`` checks the sinks itself and converts nothing
    of a call that `loguru` drops.
    """
    collected: list[str] = []
    methods: list[str] = []

    class Spam(loguru.Logurud):
        logger = _sinks(sink, collected)

        @classmethod
        def _emit(cls, *arguments: typing.Any, **keywords: typing.Any) -> None:
            methods.append(arguments[1])
            super()._emit(*arguments, **keywords)

    spam: typing.Any = Spam
    spam.info('%s', Explosive())
    assert (methods, collected) == (['info'], [])


def _forwarding(method: str) -> typing.Any:
    """Return a ``LoggerBase`` subclass whose ``method`` passes every argument.

    The override is built with ``type`` and calls ``super()`` with explicit
    arguments, as ``_prefixing`` does, and passes keyword arguments as
    well.
    """
    holder: list[typing.Any] = []

    def intermediate(
        cls: typing.Any, *args: typing.Any, **kwargs: typing.Any
    ) -> None:
        make_proxy: typing.Any = super
        proxy: typing.Any = make_proxy(holder[0], cls)
        getattr(proxy, method)(*args, **kwargs)

    middle: type = type(
        'Intermediate',
        (logger_module.LoggerBase,),
        {method: classmethod(intermediate)},
    )
    holder.append(middle)
    return middle


@pytest.mark.parametrize(
    'arguments',
    [{'exc_info': False}, {'extra': {'spam': 1}}],
    ids=['exc_info', 'extra'],
)
@pytest.mark.parametrize(('method', 'leading'), _EXTRA_METHODS)
def test_override_below_logurud_translates_exc_info_and_extra(
    records: list[typing.Any],
    arguments: dict[str, object],
    method: str,
    leading: tuple[object, ...],
) -> None:
    """Translate a call with ``exc_info`` or ``extra`` after an override.

    ``LoggerBase`` hands such a call to the translation of ``Logurud``,
    which logs it through ``_emit``, so the record names the override and
    carries the ``extra``.
    """
    middle: typing.Any = _forwarding(method)
    both: typing.Any = type('Both', (loguru.Logurud, middle), {})
    getattr(both, method)(*leading, 'value', **arguments)

    (record,) = records
    assert record['message'] == 'value'
    assert record['function'] == 'intermediate'
    assert dict(record['extra']).get('spam') == (
        1 if 'extra' in arguments else None
    )


def test_logurud_patch_after_first_call_reaches_subclass() -> None:
    """Reach a patch of ``Logurud.info`` from a subclass that logged before.

    The mock gets the arguments of the caller, as in 5.0.0, and the
    subclass logs through ``Logurud`` again once the patch is gone.
    """
    collected: list[str] = []

    class Spam(loguru.Logurud):
        logger = _sinks('take', collected)

    spam: typing.Any = Spam
    spam.info('x %s', 1)
    with mock.patch.object(loguru.Logurud, 'info') as patched:
        spam.info('x %s', 2, extra={'spam': 1})
    spam.info('x %s', 3)
    patched.assert_called_once_with('x %s', 2, extra={'spam': 1})
    assert collected == ['x 1\n', 'x 3\n']


def test_logurud_emit_override_gets_the_5_0_arguments() -> None:
    """Hand an ``_emit`` of a subclass the arguments of 5.0.0.

    The ``extra`` arrives as its pairs and the depth names the caller of
    the log method.
    """
    seen: list[tuple[tuple[object, ...], dict[str, object]]] = []
    target: typing.Any = _sinks('none', [])

    class Spam(loguru.Logurud):
        logger = target

        @classmethod
        def _emit(cls, *arguments: typing.Any, **keywords: typing.Any) -> None:
            seen.append((arguments, keywords))

    spam: typing.Any = Spam
    spam.info('%s', 'eggs', exc_info=True, extra={'a': 1})
    assert seen == [
        (
            (target, 'info', (), '%s', ('eggs',), True, [('a', 1)], {}, 2),
            {},
        )
    ]


def _keywords_logger(
    keywords: object, calls: list[str], route: str
) -> tuple[typing.Any, typing.Any]:
    """Return a ``Logurud`` subclass with a mock logger and ``keywords``.

    Its ``_log_kwargs`` returns ``keywords``, and every ``opt()`` call of
    the mock logger is recorded in ``calls`` before it returns the mock,
    which ``bind()`` returns as well. With the route ``super_emit`` the
    class has an ``_emit`` of its own that hands every call to the
    ``_emit`` of ``Logurud``.
    """
    target: typing.Any = mock.MagicMock()
    holder: list[typing.Any] = []

    def opt(**options: object) -> typing.Any:
        calls.append('opt')
        return target

    def log_kwargs(
        cls: type[typing.Any],
        /,
        exc_info: object,
        stack_info: bool,
        stacklevel: int,
        extra: object,
    ) -> object:
        return keywords

    def emit(cls: type[typing.Any], /, *arguments: object) -> None:
        make_proxy: typing.Any = super
        make_proxy(holder[0], cls)._emit(*arguments)

    target.opt.side_effect = opt
    target.bind.return_value = target
    namespace: dict[str, object] = {
        'logger': target,
        '_log_kwargs': classmethod(log_kwargs),
    }
    if route == 'super_emit':
        namespace['_emit'] = classmethod(emit)
    # Built with `type`, as the annotation of `Logurud.logger` refuses a
    # mock logger.
    spam: typing.Any = type('Spam', (loguru.Logurud,), namespace)
    holder.append(spam)
    return spam, target


@pytest.mark.parametrize('route', ['translated', 'extra', 'super_emit'])
@pytest.mark.parametrize(('method', 'leading'), _EXTRA_METHODS)
def test_logurud_reads_the_keywords_before_opt(
    method: str,
    leading: tuple[object, ...],
    route: str,
) -> None:
    """Read the keywords of ``_log_kwargs`` before ``opt()``, as 5.0.0 did.

    A logger from the class body that is not a `loguru` logger sees the
    calls of 5.0.0: ``items()`` of the keywords comes first, and keywords
    that are no mapping raise before ``opt()`` is called. That holds for a
    call that the log method logs itself, for one with ``extra`` and for
    one that an ``_emit`` of a subclass hands to ``Logurud._emit``.
    """
    calls: list[str] = []
    extra: dict[str, object] = {'extra': {'a': 1}} if route == 'extra' else {}

    class Keywords(dict[str, object]):
        def items(self) -> typing.Any:
            calls.append('items')
            return super().items()

    spam: typing.Any
    spam, _ = _keywords_logger(Keywords(user='spam'), calls, route)
    getattr(spam, method)(*leading, 'x %s', 1, **extra)
    assert calls == ['items', 'opt']

    eggs: typing.Any
    target: typing.Any
    eggs, target = _keywords_logger(None, calls, route)
    with pytest.raises(AttributeError, match='items'):
        getattr(eggs, method)(*leading, 'x %s', 1, **extra)
    # The `extra` is bound before the keywords are read, as in 5.0.0.
    assert [name for name, *_ in target.mock_calls] == (
        ['bind'] if route == 'extra' else []
    )
