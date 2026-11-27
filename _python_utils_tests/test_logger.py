# mypy: disable-error-code=misc
"""Tests for the loguru mixin in ``python_utils.loguru``."""

import collections.abc
import functools
import logging
import typing

import loguru as loguru_lib
import pytest

from python_utils import loguru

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

    # The checkers type the log methods for calls on an instance.
    my_class: typing.Any = MyClass
    my_class.info('spam')
    assert messages == ['spam\n']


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
    assert Parent.logger is custom
    assert Child.logger is custom
    assert Other.logger is not custom
    assert Other.logger is Other().logger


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


@pytest.mark.parametrize(
    ('message', 'args'),
    [
        ('spam', (5,)),
        ('%s %s', (5,)),
        ('%d', ('eggs',)),
    ],
)
def test_logurud_reports_a_percent_mismatch(
    message: str, args: tuple[object, ...]
) -> None:
    """Raise the error of the ``%`` operator for arguments that do not fit."""

    class MyClass(loguru.Logurud):
        pass

    with pytest.raises(TypeError):
        _: str = message % args

    with pytest.raises(TypeError):
        MyClass().info(message, *args)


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
        logger = loguru_lib.logger.bind(spam='eggs')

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

    assert len(records) == 11
    assert {record['function'] for record in records} == {
        'test_logurud_records_name_the_caller'
    }
    assert {record['file'].name for record in records} == {'test_logger.py'}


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


def test_logurud_log_keeps_the_level_errors_of_loguru() -> None:
    """Leave a level that loguru rejects to loguru."""

    class MyClass(loguru.Logurud):
        pass

    my_class: typing.Any = MyClass()
    sink_id: int = loguru_lib.logger.add(lambda message: None, level=0)
    try:
        with pytest.raises(ValueError, match='positive integer'):
            my_class.log(-1, 'spam')

        with pytest.raises(TypeError, match='Invalid level'):
            my_class.log(2.5, 'spam')
    finally:
        loguru_lib.logger.remove(sink_id)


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
