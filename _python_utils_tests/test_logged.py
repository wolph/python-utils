"""Tests for the logging mixins in ``python_utils.logger``."""

import abc
import functools
import inspect
import io
import logging
import sys
import types
import typing

import pytest

from _python_utils_tests import colliding
from python_utils import logger, loguru


def records_of(
    caplog: pytest.LogCaptureFixture, name: str
) -> list[logging.LogRecord]:
    """Return the captured records of the logger called ``name``."""
    return [record for record in caplog.records if record.name == name]


def test_exception_logs_traceback(caplog: pytest.LogCaptureFixture) -> None:
    """Attach the active exception to the record, like ``logging`` does."""

    class Spam(logger.Logged):
        pass

    spam: Spam = Spam()
    name: str = Spam.logger.name
    with caplog.at_level(logging.DEBUG, logger=name):
        try:
            int('eggs')
        except ValueError:
            spam.exception('bacon')

    record: logging.LogRecord = records_of(caplog, name)[-1]
    assert record.exc_info
    assert record.exc_info[0] is ValueError


def test_exception_without_traceback(caplog: pytest.LogCaptureFixture) -> None:
    """Leave the traceback out when ``exc_info`` is switched off."""

    class Spam(logger.Logged):
        pass

    spam: Spam = Spam()
    name: str = Spam.logger.name
    with caplog.at_level(logging.DEBUG, logger=name):
        try:
            int('eggs')
        except ValueError:
            spam.exception('bacon', exc_info=False)

    record: logging.LogRecord = records_of(caplog, name)[-1]
    assert not record.exc_info


def test_records_name_the_caller(caplog: pytest.LogCaptureFixture) -> None:
    """Report the calling function in every record, not the mixin."""

    class Spam(logger.Logged):
        pass

    spam: Spam = Spam()
    name: str = Spam.logger.name
    with caplog.at_level(logging.DEBUG, logger=name):
        spam.debug('debug')
        spam.info('info')
        spam.warning('warning')
        spam.error('error')
        spam.critical('critical')
        spam.exception('exception')
        spam.log(logging.INFO, 'log')

    records: list[logging.LogRecord] = records_of(caplog, name)
    assert len(records) == 7
    assert {record.funcName for record in records} == {
        'test_records_name_the_caller'
    }
    assert {record.filename for record in records} == {'test_logged.py'}


def log_one_frame_up(spam: logger.Logged) -> None:
    """Log a record that points at the caller of this helper."""
    spam.info('eggs', stacklevel=2)


def test_stacklevel_counts_from_the_caller(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Count an explicit ``stacklevel`` from the calling function."""

    class Spam(logger.Logged):
        pass

    spam: Spam = Spam()
    name: str = Spam.logger.name
    with caplog.at_level(logging.DEBUG, logger=name):
        log_one_frame_up(spam)

    record: logging.LogRecord = records_of(caplog, name)[-1]
    assert record.funcName == 'test_stacklevel_counts_from_the_caller'


class Bacon:
    """A base class whose ``__new__`` needs the constructor arguments."""

    value: int

    def __new__(cls, value: int) -> 'Bacon':
        """Store ``value`` on the new instance."""
        self: Bacon = super().__new__(cls)
        self.value = value
        return self


def test_new_forwards_arguments_to_builtin() -> None:
    """Keep the value of a built-in type that is created in ``__new__``."""

    class LoggedInt(logger.Logged, int):
        pass

    class LoggedStr(logger.Logged, str):
        pass

    number: LoggedInt = LoggedInt(5)
    octal: LoggedInt = LoggedInt('7', base=8)
    text: LoggedStr = LoggedStr('spam')
    assert number == 5
    assert octal == 7
    assert text == 'spam'


def test_new_forwards_arguments_to_base() -> None:
    """Pass the constructor arguments on to the next ``__new__``."""

    class Eggs(logger.Logged, Bacon):
        pass

    eggs: Eggs = Eggs(5)
    assert eggs.value == 5
    eggs_logger: typing.Any = Eggs.logger
    assert eggs_logger.name.endswith('.Eggs')


def test_new_accepts_arguments_for_init() -> None:
    """Keep accepting arguments that only ``__init__`` uses."""

    class Spam(logger.Logged):
        def __init__(self, value: int, name: str = 'spam') -> None:
            """Store both arguments on the instance."""
            self.value: int = value
            self.name: str = name

    spam: Spam = Spam(1, name='eggs')
    assert (spam.value, spam.name) == (1, 'eggs')


class Singleton:
    """A base class whose ``__new__`` takes no constructor arguments."""

    instance: 'Singleton | None' = None

    def __new__(cls) -> 'Singleton':
        """Create the one instance on the first call and reuse it after."""
        if cls.instance is None:
            cls.instance = super().__new__(cls)

        return cls.instance


def test_new_falls_back_without_arguments() -> None:
    """Keep working with a base ``__new__`` that takes no arguments."""

    class Config(logger.Logged, Singleton):
        def __init__(self, path: str = 'defaults.ini') -> None:
            """Store the path on the instance."""
            self.path: str = path

    config: Config = Config('settings.ini')
    assert config.path == 'settings.ini'
    made: typing.Any = Config('other.ini')
    assert made is config


def test_new_reports_the_first_error() -> None:
    """Raise the error of the forwarded call when no call works."""

    class Eggs(logger.Logged, Bacon):
        def __init__(self, *args: int) -> None:
            """Accept any number of arguments."""

    # The message is the interpreter's own and differs on PyPy.
    with pytest.raises(TypeError):
        Eggs(1, 2)


class Sized:
    """A base class whose ``__new__`` binds a value and then measures it."""

    size: int

    def __new__(cls, value: typing.Any = ()) -> 'Sized':
        """Store the length of ``value`` on the new instance."""
        self: Sized = super().__new__(cls)
        self.size = len(value)
        return self


@pytest.mark.parametrize(
    ('base', 'args'),
    [
        (int, ([1],)),
        (int, (None,)),
        (int, (1, 2, 3)),
        (float, (None,)),
        (tuple, (5,)),
        (str, (1, 2, 3)),
        (bytes, ('abc',)),
    ],
)
def test_new_keeps_the_error_of_a_builtin(
    base: type, args: tuple[typing.Any, ...]
) -> None:
    """Raise the ``TypeError`` of a built-in type that rejects its value."""
    logged: type = type('LoggedBuiltin', (logger.Logged, base), {})
    with pytest.raises(TypeError):
        base(*args)

    with pytest.raises(TypeError):
        logged(*args)


def test_new_keeps_the_error_of_a_base_without_init() -> None:
    """Raise the error of a base ``__new__`` when no ``__init__`` exists."""

    class Spam(logger.Logged, Sized):
        pass

    made: typing.Any = Spam('eggs')
    assert made.size == 4
    with pytest.raises(TypeError, match='len'):
        Spam(5)


def test_new_keeps_the_error_from_the_body_of_new() -> None:
    """Raise a ``TypeError`` from inside a ``__new__`` that took the call.

    The signature of ``Sized.__new__`` binds the argument, so it is not an
    argument for ``__init__`` and a second call without it would hide the
    error behind the default value.
    """

    class Spam(logger.Logged, Sized):
        def __init__(self, value: typing.Any = ()) -> None:
            """Accept the same value as ``Sized.__new__``."""

    made: typing.Any = Spam('eggs')
    assert made.size == 4
    with pytest.raises(TypeError, match='len'):
        Spam(5)


def cls_only(cls: type[typing.Any]) -> typing.Any:
    """Advertise a ``__new__`` that takes no constructor arguments."""
    return object.__new__(cls)


class Decorated:
    """A base class whose ``__new__`` advertises less than it takes.

    Below, ``functools.update_wrapper`` gives the method the signature of
    ``cls_only``, which is the one that ``inspect.signature`` reports by
    default.
    """

    size: int

    def __new__(cls, value: typing.Any = ()) -> 'Decorated':
        """Store the length of ``value`` on the new instance."""
        self: Decorated = object.__new__(cls)
        self.size = len(value)
        return self


# What ``functools.wraps`` does as a decorator, which mypy does not take on
# a constructor.
functools.update_wrapper(vars(Decorated)['__new__'].__func__, cls_only)


def test_new_keeps_the_error_from_the_body_of_a_decorated_new() -> None:
    """Bind against the ``__new__`` that is called, not what it wraps.

    ``Decorated.__new__`` takes the value and raises from its body. The
    signature that it advertises does not bind the value, and a second
    call without it would return an instance with the default (R4-01).
    """

    class Spam(logger.Logged, Decorated):
        def __init__(self, value: typing.Any = ()) -> None:
            """Accept the same value as ``Decorated.__new__``."""

    made: typing.Any = Spam('eggs')
    assert made.size == 4
    with pytest.raises(TypeError, match='len'):
        Spam(5)


class Unreadable:
    """A base class whose ``__new__`` has a signature nothing can read."""

    def __new__(cls) -> 'Unreadable':
        """Create the instance without any constructor arguments."""
        return object.__new__(cls)


vars(Unreadable)['__new__'].__func__.__signature__ = 'spam'


def test_new_falls_back_when_the_signature_cannot_be_read() -> None:
    """Leave the arguments out for a ``__new__`` that did not take them.

    ``Unreadable.__new__`` takes no arguments, so the call with one fails
    before the method runs and the argument is for ``__init__``, as it
    was in 4.2.2. The signature that ``inspect`` cannot read plays no
    part in that (PR4-01).
    """

    class Spam(logger.Logged, Unreadable):
        def __init__(self, value: int = 0) -> None:
            """Accept a value that ``Unreadable.__new__`` does not take."""
            self.value: int = value

    made: typing.Any = Spam()
    assert made.value == 0
    made = Spam(5)
    assert made.value == 5


class Misadvertised:
    """A base class whose ``__new__`` advertises a valid, wrong signature.

    The method is ``Sized.__new__`` with a counter. Below it gets a
    ``__signature__`` that only has ``cls``, which ``inspect.signature``
    reports in place of the real parameters.

    Attributes:
        calls: How many times ``__new__`` ran.
    """

    calls: typing.ClassVar[int] = 0
    size: int

    def __new__(cls, value: typing.Any = ()) -> 'Misadvertised':
        """Store the length of ``value`` on the new instance."""
        Misadvertised.calls += 1
        self: Misadvertised = super().__new__(cls)
        self.size = len(value)
        return self


vars(Misadvertised)['__new__'].__func__.__signature__ = inspect.signature(
    cls_only
)


def test_new_keeps_the_error_from_the_body_of_a_misadvertised_new() -> None:
    """Judge a ``TypeError`` by where it was raised (PR4-01).

    ``Misadvertised.__new__`` takes the value and raises from its body.
    The signature that it advertises does not bind the value, so a check
    of that signature called the method a second time without the value
    and returned an instance of size 0.
    """

    class Spam(logger.Logged, Misadvertised):
        def __init__(self, value: typing.Any = ()) -> None:
            """Accept the same value as ``Misadvertised.__new__``."""

    with pytest.raises(TypeError):
        inspect.signature(Misadvertised.__new__).bind(Spam, 5)

    Misadvertised.calls = 0
    made: typing.Any = Spam('eggs')
    assert made.size == 4
    assert Misadvertised.calls == 1
    with pytest.raises(TypeError, match='len'):
        Spam(5)

    assert Misadvertised.calls == 2


def test_new_falls_back_for_a_keyword_that_new_does_not_take() -> None:
    """Leave out keyword arguments that only ``__init__`` takes."""

    class Spam(logger.Logged, Sized):
        def __init__(self, value: typing.Any = (), name: str = '') -> None:
            """Accept a name that ``Sized.__new__`` does not take."""
            self.name: str = name

    spam: Spam = Spam('eggs', name='bacon')
    assert (spam.size, spam.name) == (0, 'bacon')


def test_new_keeps_the_error_of_a_builtin_for_init_arguments() -> None:
    """Raise the error of a built-in base for arguments of ``__init__``.

    ``int.__new__`` rejects a second argument in native code, the same
    way it rejects a value, so the error cannot tell the two apart. A
    second call without the arguments returned ``0`` in 4.2.2 and hid a
    rejected value as well (PR4-R4-01).
    """

    class Named(logger.Logged, int):
        def __init__(self, value: int = 0, name: str = 'spam') -> None:
            """Store the name on the instance."""
            self.name: str = name

    made: typing.Any = Named(5)
    assert made == 5
    made = Named(5)
    assert made.name == 'spam'
    with pytest.raises(TypeError):
        Named(5, 'eggs')

    with pytest.raises(TypeError):
        Named(5, name='eggs')


@pytest.mark.parametrize(
    ('base', 'args'),
    [
        (int, ([1],)),
        (int, (None,)),
        (int, (5, 'eggs')),
        (float, (None,)),
        (float, ([1],)),
        (str, ('spam', 'eggs')),
        (tuple, (5,)),
        (tuple, (None,)),
    ],
)
def test_new_keeps_the_error_of_a_builtin_with_init(
    base: type, args: tuple[typing.Any, ...]
) -> None:
    """Raise the error of a built-in base under a Python ``__init__``.

    A native allocator rejects a value at the call, as Python rejects
    arguments that do not fit a function, so the traceback has no frame
    below the caller. Only a ``__new__`` written in Python is called again
    without the arguments, and ``object.__new__`` never gets them
    (PR4-R4-01).
    """

    def accept(self: object, *args: object) -> None:
        """Accept every argument, as the ``__init__`` of the class."""

    logged: type = type(
        'LoggedBuiltin', (logger.Logged, base), {'__init__': accept}
    )
    with pytest.raises(TypeError):
        base(*args)

    with pytest.raises(TypeError):
        logged(*args)


def test_new_keeps_the_error_of_int_with_init() -> None:
    """Raise the ``TypeError`` of ``int`` for ``None`` and for a list.

    ``Number(None)`` and ``Number([1])`` returned ``0`` (PR4-R4-01).
    """

    class Number(logger.Logged, int):
        def __init__(self, value: object) -> None:
            """Accept the value that ``int`` gets."""

    made: typing.Any = Number(5)
    assert made == 5
    with pytest.raises(TypeError):
        Number(None)

    with pytest.raises(TypeError):
        Number([1])


class Allocated:
    """An instance that ``allocate`` creates.

    Attributes:
        size: The length of the value that the instance was created with.
    """

    size: int


def allocate(cls: type[Allocated], value: typing.Any = ()) -> Allocated:
    """Create an instance that stores the length of ``value``."""
    instance: Allocated = object.__new__(cls)
    instance.size = len(value)
    return instance


class PartialAllocated(Allocated):
    """A base class whose ``__new__`` is a ``functools.partial``.

    A partial has no code object of its own, the function that it calls
    has.
    """


# Set after the class body, because mypy does not take a partial there.
type.__setattr__(
    PartialAllocated, '__new__', staticmethod(functools.partial(allocate))
)


def test_new_keeps_the_error_from_a_partial_allocator() -> None:
    """Raise a ``TypeError`` from inside an allocator behind a partial.

    The partial took the value and ``allocate`` raised from its body, which
    leaves a frame in the traceback. A second call without the value
    returned an instance of size 0 (PR4-R3-01). An argument that the
    allocator does not take is still left for ``__init__``.
    """

    class Spam(logger.Logged, PartialAllocated):
        def __init__(self, value: typing.Any = (), name: str = '') -> None:
            """Accept the value and a name that only this method takes."""
            self.name: str = name

    made: typing.Any = Spam('eggs')
    assert made.size == 4
    with pytest.raises(TypeError, match='len'):
        Spam(5)

    spam: Spam = Spam('eggs', 'bacon')
    assert (spam.size, spam.name) == (0, 'bacon')


def refuse_int() -> int:
    """Raise the ``TypeError`` of a value that is no number."""
    raise TypeError('no int for you')


class Unconvertible:
    """An object whose conversion to ``int`` raises ``TypeError``."""

    def __int__(self) -> int:
        """Refuse the conversion from Python code, in a frame of its own."""
        return refuse_int()


def test_new_keeps_the_error_of_a_conversion_method() -> None:
    """Raise a ``TypeError`` from the ``__int__`` that ``int`` calls.

    ``int.__new__`` took the argument and called a method written in
    Python, which raised. A second call without the argument returned
    ``0`` (PR4-R3-01).
    """

    class Number(logger.Logged, int):
        def __init__(self, *args: object) -> None:
            """Accept what ``int`` accepts."""

    with pytest.raises(TypeError, match='no int for you'):
        int(Unconvertible())

    with pytest.raises(TypeError, match='no int for you'):
        Number(Unconvertible())


def test_logger_is_created_at_first_use() -> None:
    """Create the logger of a class when it is first used.

    ``logging.config.dictConfig`` disables every logger that exists when it
    runs. A logger that is created when the class is defined would be gone
    for an application that configures logging after its imports. The first
    use is the first instance or the first read of ``logger`` on the class,
    whichever comes first.
    """

    class LateSpam(logger.Logged):
        pass

    class LateEggs(logger.Logged):
        pass

    spam: str = f'{LateSpam.__module__}.LateSpam'
    eggs: str = f'{LateEggs.__module__}.LateEggs'
    assert spam not in logging.Logger.manager.loggerDict
    assert eggs not in logging.Logger.manager.loggerDict
    assert 'logger' not in vars(LateSpam)

    LateSpam()
    assert spam in logging.Logger.manager.loggerDict
    assert eggs not in logging.Logger.manager.loggerDict
    late_spam_logger: typing.Any = LateSpam.logger
    assert late_spam_logger.name == spam

    late_eggs_logger: typing.Any = LateEggs.logger
    assert late_eggs_logger.name == eggs
    assert eggs in logging.Logger.manager.loggerDict
    assert 'logger' not in vars(LateEggs)


def test_class_logs_before_first_instance(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log through the class methods before any instance exists."""

    class Spam(logger.Logged):
        pass

    # Typed calls on the class and on an instance (R4-02): the checkers
    # run over this file, and a call they reject fails the type check.
    name: str = f'{Spam.__module__}.Spam'
    with caplog.at_level(logging.DEBUG, logger=name):
        Spam.info('eggs')
        Spam.log(logging.WARNING, 'bacon %s', 1, extra={'spam': 1})
        Spam().error('sausage')

    records: list[logging.LogRecord] = records_of(caplog, name)
    assert [record.getMessage() for record in records] == [
        'eggs',
        'bacon 1',
        'sausage',
    ]
    assert {record.funcName for record in records} == {
        'test_class_logs_before_first_instance'
    }


def test_logged_passes_as_logger_protocol(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Accept a ``Logged`` object where a ``LoggerProtocol`` is asked."""

    class Spam(logger.Logged):
        """A class that logs through `logging`."""

    class Eggs(Spam):
        """A subclass that overrides one of the log methods."""

        @classmethod
        def debug(cls, msg: object, *args: object, **kwargs: object) -> None:
            """Log ``msg`` as a warning instead."""
            cls.warning(msg, *args)

    def log_through(target: logger.LoggerProtocol) -> None:
        """Log one line through anything that has the logger methods."""
        target.debug('bacon')

    # The checkers run over this file as well, and an argument they reject
    # fails the type check. basedpyright and pyright rejected both objects
    # in 5.0.0: they compare a protocol with a method as it is declared,
    # and the log methods were declared as a wrapper type of their own.
    spam: str = f'{Spam.__module__}.Spam'
    eggs: str = f'{Eggs.__module__}.Eggs'
    with caplog.at_level(logging.DEBUG):
        log_through(Spam())
        log_through(Eggs())

    assert [
        (record.levelname, record.getMessage())
        for record in records_of(caplog, spam)
    ] == [('DEBUG', 'bacon')]
    assert [
        (record.levelname, record.getMessage())
        for record in records_of(caplog, eggs)
    ] == [('WARNING', 'bacon')]


def test_logurud_passes_as_logger_protocol() -> None:
    """Accept a ``Logurud`` object where a ``LoggerProtocol`` is asked."""

    class Spam(loguru.Logurud):
        """A class that logs through `loguru`."""

    # Checked by the type checkers, as in the test above. At run time the
    # protocol only asks for the methods to be there.
    target: logger.LoggerProtocol = Spam()
    names: tuple[str, ...] = (
        'debug',
        'info',
        'warning',
        'error',
        'critical',
        'exception',
        'log',
    )
    assert all(callable(getattr(target, name)) for name in names)


def test_subclass_gets_its_own_logger() -> None:
    """Name the logger of a subclass after the subclass at every moment."""

    class Parent(logger.Logged):
        pass

    class Child(Parent):
        pass

    Parent()
    parent_logger: typing.Any = Parent.logger
    assert parent_logger.name.endswith('.Parent')
    child_logger: typing.Any = Child.logger
    assert child_logger.name.endswith('.Child')
    child_logger = Child.logger
    parent_logger = Parent.logger
    assert child_logger is not parent_logger

    Child()
    parent_logger = Parent.logger
    assert parent_logger.name.endswith('.Parent')
    child_logger = Child.logger
    assert child_logger.name.endswith('.Child')
    made: typing.Any = Child()
    made_logger: typing.Any = made.logger
    child_logger = Child.logger
    assert made_logger is child_logger


def test_classes_with_one_name_share_a_logger() -> None:
    """Give two classes of one module and name the same logger (PR4-R3-06).

    The name in the registry of ``logging`` is what logging configuration
    refers to, so it stays the identity of the default logger. A subclass
    that takes the name and module of its parent, and an unrelated class
    of the same name, share the logger, its level and its handlers.
    """

    class Twin(logger.Logged):
        pass

    def other_twin() -> type[logger.Logged]:
        """Define an unrelated class with the same module and name."""

        class Twin(logger.Logged):
            pass

        return Twin

    copy: type[logger.Logged] = type(
        Twin.__name__, (Twin,), {'__module__': Twin.__module__}
    )
    unrelated: type[logger.Logged] = other_twin()
    copy_logger: typing.Any = copy.logger
    twin_logger: typing.Any = Twin.logger
    assert copy_logger is twin_logger
    unrelated_logger: typing.Any = unrelated.logger
    twin_logger = Twin.logger
    assert unrelated_logger is twin_logger
    found_logger: logging.Logger = logging.getLogger(f'{Twin.__module__}.Twin')
    twin_logger = Twin.logger
    assert twin_logger is found_logger

    level: int = Twin.logger.level
    try:
        copy.logger.setLevel(logging.ERROR)
        twin_logger = Twin.logger
        assert twin_logger.level == logging.ERROR
        made: typing.Any = unrelated()
        made_logger: typing.Any = made.logger
        assert made_logger.level == logging.ERROR
    finally:
        Twin.logger.setLevel(level)


def test_subclass_inherits_class_body_logger() -> None:
    """Let a subclass use the logger from the class body of its parent.

    An instance does not change which logger a class has, so the custom
    logger stays after ``Parent()`` and ``Child()``.
    """
    custom: logging.Logger = logging.getLogger('python_utils.tests.custom')

    class Parent(logger.Logged):
        logger = custom

    class Child(Parent):
        pass

    child_logger: typing.Any = Child.logger
    assert child_logger is custom
    Parent()
    Child()
    parent_logger: typing.Any = Parent.logger
    assert parent_logger is custom
    child_logger = Child.logger
    assert child_logger is custom


def test_logger_assigned_on_class_wins() -> None:
    """Prefer a logger that is assigned on a class over the default one.

    The assignment counts for the subclasses too, also for one that used
    its default logger before.
    """
    custom: logging.Logger = logging.getLogger('python_utils.tests.assigned')

    class Parent(logger.Logged):
        pass

    class Child(Parent):
        pass

    class Sibling(Parent):
        logger = logging.getLogger('python_utils.tests.sibling')

    child_logger: typing.Any = Child.logger
    assert child_logger.name.endswith('.Child')
    Parent.logger = custom
    parent_logger: typing.Any = Parent.logger
    assert parent_logger is custom
    child_logger = Child.logger
    assert child_logger is custom
    sibling_logger: typing.Any = Sibling.logger
    assert sibling_logger.name == 'python_utils.tests.sibling'

    class Late(Parent):
        pass

    late_logger: typing.Any = Late.logger
    assert late_logger is custom
    made: typing.Any = Late()
    made_logger: typing.Any = made.logger
    assert made_logger is custom
    late_logger = Late.logger
    assert late_logger is custom


@pytest.mark.parametrize(
    ('class_name', 'module', 'expected'),
    [
        (' ', '', 'python_utils.logged.unnamed'),
        ('root', '', 'python_utils.logged.root'),
        ('root', ' ', 'python_utils.logged.root'),
        ('', 'root', 'python_utils.logged.unnamed'),
        ('Spam', None, 'None.Spam'),
        ('Spam', ' eggs ', 'eggs.Spam'),
    ],
)
def test_logger_is_never_the_root_logger(
    class_name: str, module: object, expected: str
) -> None:
    """Give a class a named logger, whatever its name and module are.

    ``logging.getLogger`` returns the root logger for an empty name and for
    the name ``'root'``. A class that logs to the root logger would also
    configure it.
    """
    odd: type[logger.Logged] = type(
        class_name, (logger.Logged,), {'__module__': module}
    )
    found_logger: logging.Logger = logging.getLogger()
    odd_logger: typing.Any = odd.logger
    assert odd_logger is not found_logger
    odd_logger = odd.logger
    assert odd_logger.name == expected
    made: typing.Any = odd()
    made_logger: typing.Any = made.logger
    odd_logger = odd.logger
    assert made_logger is odd_logger


#: Marks a name that the namespace of a class does not hold.
MISSING: object = object()


@pytest.fixture
def logged_namespace() -> typing.Iterator[None]:
    """Give ``Logged`` its namespace back after a test changed it."""
    names: tuple[str, ...] = ('logger', '_python_utils_logger')
    saved: dict[str, object] = {
        name: vars(logger.Logged).get(name, MISSING) for name in names
    }
    yield
    for name, value in saved.items():
        if value is MISSING:
            if name in vars(logger.Logged):
                delattr(logger.Logged, name)
        else:
            setattr(logger.Logged, name, value)


def test_logged_default_logger_after_an_assignment_is_deleted(
    logged_namespace: None,
) -> None:
    """Restore the default loggers once ``Logged.logger`` is deleted.

    Assigning a logger to ``Logged`` itself replaced the only default
    lookup, so after deleting it again ``Logged`` and every subclass
    without a logger of its own had none, and construction raised
    ``AttributeError`` (S14, review PR4-R6-06).
    """

    class Child(logger.Logged):
        pass

    custom: logging.Logger = logging.getLogger('python_utils.tests.custom')
    logger.Logged.logger = custom
    child_logger: typing.Any = Child.logger
    assert child_logger is custom
    made: typing.Any = Child()
    made_logger: typing.Any = made.logger
    assert made_logger is custom
    del logger.Logged.logger
    found_logger: logging.Logger = logging.getLogger(f'{__name__}.Child')
    child_logger = Child.logger
    assert child_logger is found_logger
    made = Child()
    made_logger = made.logger
    child_logger = Child.logger
    assert made_logger is child_logger
    logged_logger: typing.Any = logger.Logged.logger
    assert logged_logger.name == 'python_utils.logger.Logged'
    made = logger.Logged()
    made_logger = made.logger
    logged_logger = logger.Logged.logger
    assert made_logger is logged_logger


class LoggerPerClass:
    """A descriptor that gives every class a logger named after it."""

    def __get__(self, instance: object, owner: type) -> logging.Logger:
        """Return the logger of ``owner``."""
        return logging.getLogger(f'python_utils.tests.per.{owner.__name__}')


def test_logged_logger_of_a_mixin_after_it() -> None:
    """Use the logger of a mixin that comes after ``Logged`` (PR4-R7-01).

    The default lookup of ``Logged`` comes before such a mixin in the
    method resolution order, so it gave the default logger where 4.2.2
    found the logger of the mixin, before the first instance at least.
    The mixin's logger wins before and after the first instance, a
    descriptor there is bound to the class that is asked, and no default
    logger is made for the class.
    """
    custom: logging.Logger = logging.getLogger('python_utils.tests.mixin')

    class Configured:
        logger: typing.Any = custom

    class Child(logger.Logged, Configured):
        pass

    class PerClass:
        logger: typing.Any = LoggerPerClass()

    class Other(logger.Logged, PerClass):
        pass

    child_logger: typing.Any = Child.logger
    assert child_logger is custom
    made: typing.Any = Child()
    made_logger: typing.Any = made.logger
    assert made_logger is custom
    child_logger = Child.logger
    assert child_logger is custom
    other_logger: typing.Any = Other.logger
    assert other_logger.name == 'python_utils.tests.per.Other'
    made = Other()
    made_logger = made.logger
    other_logger = Other.logger
    assert made_logger is other_logger
    assert '_python_utils_logger' not in vars(Child)
    assert '_python_utils_logger' not in vars(Other)
    del Configured.logger
    found_logger: logging.Logger = logging.getLogger(f'{__name__}.Child')
    child_logger = Child.logger
    assert child_logger is found_logger


class Allocator:
    """An allocator object whose ``__call__`` is written in Python."""

    def __call__(self, cls: type[object]) -> object:
        """Create the instance without any constructor arguments."""
        return object.__new__(cls)


class Rejecting:
    """An allocator object whose ``__call__`` raises from its body."""

    def __call__(self, cls: type, *args: object) -> object:
        """Take the arguments and fail from the body."""
        raise TypeError('rejected in the body')


class Forwarding:
    """An allocator object whose ``__call__`` is another such object."""

    __call__ = Allocator()


class StaticCall:
    """An allocator object whose ``__call__`` is a static method."""

    @staticmethod
    def __call__(kind: type[object]) -> object:
        """Create the instance without any constructor arguments."""
        return object.__new__(kind)


class ClassCall:
    """An object whose ``__call__`` is a class method."""

    @classmethod
    def __call__(cls, kind: type[object]) -> object:
        """Create the instance without any constructor arguments."""
        return object.__new__(kind)


class Initialiser:
    """An ``__init__`` object whose ``__call__`` is written in Python."""

    def __call__(self, value: object = None) -> None:
        """Accept the value of the instance."""


def store_value(self: typing.Any, value: int) -> None:
    """Store the value on the instance, as an ``__init__``."""
    self.value = value


def logged_child(mixin: type, allocator: typing.Any) -> typing.Any:
    """Return a class of ``mixin`` over a base with ``allocator`` as new.

    Args:
        mixin: ``Logged`` or ``Logurud``.
        allocator: The object that creates the instance.

    Returns:
        The class, with an ``__init__`` that stores its value.
    """
    base: type = type('Base', (), {})
    type.__setattr__(base, '__new__', staticmethod(allocator))
    return type('Child', (mixin, base), {'__init__': store_value})


@pytest.mark.parametrize(
    'allocator',
    [
        Allocator(),
        functools.partial(Allocator()),
        Forwarding(),
        StaticCall(),
    ],
    ids=['object', 'partial of an object', 'nested object', 'static'],
)
def test_new_falls_back_for_an_allocator_object(allocator: object) -> None:
    """Retry without arguments for an allocator object (PR4-R8-01).

    The ``__call__`` of the object is written in Python and rejects the
    value at the call, before its body runs, as a ``__new__`` written in
    Python does. Only a function with a code object of its own counted
    as Python, so the ``TypeError`` was raised where 4.2.2 created the
    instance and handed the value to ``__init__``.
    """
    child_class: typing.Any = logged_child(logger.Logged, allocator)
    made: typing.Any = child_class(5)
    assert made.value == 5


def test_new_keeps_the_error_from_the_body_of_an_allocator_object() -> None:
    """Raise the ``TypeError`` that the body of ``__call__`` raises."""
    child_class: typing.Any = logged_child(logger.Logged, Rejecting())
    with pytest.raises(TypeError, match='rejected in the body'):
        child_class(5)


def test_new_falls_back_for_an_init_object() -> None:
    """Retry without arguments for an ``__init__`` object (PR4-R8-01).

    The same rule as for the allocator: an ``__init__`` whose ``__call__``
    is written in Python can take the arguments that ``__new__`` refused.
    """

    class Plain:
        def __new__(cls) -> 'Plain':
            """Create the instance without any constructor arguments."""
            return super().__new__(cls)

    class Child(logger.Logged, Plain):
        pass

    type.__setattr__(Child, '__init__', Initialiser())
    made: typing.Any = Child(5)
    assert isinstance(made, Child)


class Inherited(Allocator):
    """An allocator object that inherits its ``__call__``."""


class Looping:
    """An object whose ``__call__`` is an object that leads back to it."""


class LoopingBack:
    """The second object of the loop of ``Looping``."""


type.__setattr__(Looping, '__call__', LoopingBack())
type.__setattr__(LoopingBack, '__call__', Looping())


def python_allocator(kind: type[object], value: object = None) -> object:
    """Create an instance of ``kind``, a function written in Python."""
    return object.__new__(kind)


#: Objects that claim ``functools.partial`` or ``staticmethod`` as their
#: ``__class__`` and point at ``python_allocator``, while calling them runs
#: the native ``object.__new__``.
ClaimsPartial: type = type(
    'ClaimsPartial',
    (),
    {
        '__class__': functools.partial,
        'func': python_allocator,
        '__call__': object.__new__,
    },
)
ClaimsStatic: type = type(
    'ClaimsStatic',
    (),
    {
        '__class__': staticmethod,
        '__func__': python_allocator,
        '__call__': object.__new__,
    },
)
CallsClaimsStatic: type = type(
    'CallsClaimsStatic', (), {'__call__': ClaimsStatic()}
)


@pytest.mark.parametrize(
    ('function', 'expected'),
    [
        (Inherited(), True),
        (Looping(), False),
        (5, False),
        (int.__new__, False),
        (functools.partial(int), False),
        (Allocator().__call__, True),
        (ClaimsPartial(), False),
        (CallsClaimsStatic(), False),
        (ClassCall(), True),
    ],
    ids=[
        'inherited',
        'loop',
        'not callable',
        'native',
        'partial',
        'bound',
        'claims partial',
        'claims staticmethod',
        'class method',
    ],
)
def test_runs_python_first(function: object, expected: bool) -> None:
    """Follow ``__call__`` through its class up to a loop (PR4-R8-01)."""
    runs_python_first: typing.Any = vars(logger)['_runs_python_first']
    assert runs_python_first(function) is expected


def test_new_keeps_the_error_of_an_object_that_claims_a_python_allocator() -> (
    None
):
    """Judge an allocator by its type, not its ``__class__`` (PR4-R9-7).

    Calling the object runs the native ``object.__new__``, which rejects
    the value together with its arguments. The object claims to be a
    ``functools.partial`` of a function written in Python, which
    ``isinstance`` believed, so the error was dropped and the allocator
    called again without the value.
    """
    child_class: typing.Any = logged_child(logger.Logged, ClaimsPartial())
    # The error of `object.__new__`, which PyPy calls with the object as
    # well, so it rejects the object as the type.
    with pytest.raises(
        TypeError, match=r'exactly one argument|is not a type object'
    ):
        child_class(5)


class RejectingWithMetadata(Rejecting):
    """A ``Rejecting`` allocator whose ``__code__`` property raises."""

    @property
    def __code__(self) -> types.CodeType:
        """Refuse to describe the allocator."""
        raise RuntimeError('metadata')


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_keeps_the_body_error_without_reading_metadata(
    mixin: type,
) -> None:
    """Pass on the error of the body, not of metadata (PR85-R9-ALLOCATOR).

    The allocator ran and raised ``TypeError`` from its body, which S1
    passes on. Classifying the allocator read its ``__code__`` property
    first, whose ``RuntimeError`` replaced that error.
    """
    child_class: typing.Any = logged_child(mixin, RejectingWithMetadata())
    with pytest.raises(TypeError, match='rejected in the body'):
        child_class(5)


#: The private names under which the default logger of a class is cached.
LOGGER_CACHES: frozenset[str] = frozenset(
    {'_python_utils_logger', '_python_utils_logger_later'}
)


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_default_logger_stays_when_the_bases_change(mixin: type) -> None:
    """Keep the default logger of a class whose bases are set again.

    New bases give the class a new method resolution order. The logger
    that the class created stays its logger, and the ``logger`` of a
    class after the mixin in the new order is still found first, also
    when it is assigned after the change.
    """

    class Later:
        pass

    spam_class: typing.Any = type('Spam', (mixin,), {})
    first: object = spam_class.logger
    spam_class.__bases__ = (mixin, Later)
    second: object = spam_class.logger
    assert second is first
    custom: logging.Logger = logging.getLogger('python_utils.tests.later')
    later_class: typing.Any = Later
    later_class.logger = custom
    third: object = spam_class.logger
    assert third is custom
    del later_class.logger
    spam_class.__bases__ = (mixin,)
    fourth: object = spam_class.logger
    assert fourth is first


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_later_logger_comes_before_the_default_logger_cache(
    mixin: type,
) -> None:
    """Return the ``logger`` of a later mixin before reading the cache.

    The descriptor looks up the classes after the mixin first. A class
    with one of them holds no default logger, so its cache is not read,
    and a key in its namespace that collides with the name of the cache
    is never compared, on the first lookup or on any later one.
    """

    class Configured:
        logger: logging.Logger = logging.getLogger(
            'python_utils.tests.configured'
        )

    calls: list[str] = []
    child_class: typing.Any = colliding.make_class(
        'Child',
        (mixin, Configured),
        {},
        '_python_utils_logger',
        calls,
        abc.ABCMeta,
    )
    assert child_class.logger is Configured.logger
    assert child_class.logger is Configured.logger
    assert calls == []
    assert type(child_class) is abc.ABCMeta


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_default_logger_is_created_again_after_a_failure(mixin: type) -> None:
    """Create the default logger again when the first attempt failed.

    The classes after the mixin are found and kept before the logger is
    created, so the next lookup finds them current and the logger still
    missing, and creates it then.
    """
    failures: list[RuntimeError] = [RuntimeError('no logger yet')]

    def create(cls: type) -> object:
        if failures:
            raise failures.pop()
        parent: typing.Any = typing.cast(typing.Any, super(spam_class, cls))
        return parent._create_logger()

    spam_class: typing.Any = type(
        'Spam', (mixin,), {'_create_logger': classmethod(create)}
    )
    with pytest.raises(RuntimeError, match='no logger yet'):
        _ = spam_class.logger
    created: object = spam_class.logger
    assert created is not None
    assert spam_class.logger is created


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_subclass_creation_reads_no_marker_of_a_colliding_base(
    mixin: type,
) -> None:
    """Make a subclass without comparing a key of the namespace of its base.

    The backend of a new class is worked out from its method resolution
    order alone. The marker that its base keeps is not read, as that read
    compares a key of the namespace of the base that collides with the
    name it is kept under.
    """
    calls: list[str] = []
    base: typing.Any = colliding.make_class(
        'Base', (mixin,), {}, '_python_utils_backend', calls, abc.ABCMeta
    )
    child_class: typing.Any = abc.ABCMeta('Child', (base,), {})
    assert calls == []
    assert child_class.__mro__[1] is base
    assert type(base) is abc.ABCMeta


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_logger_caches_skip_a_metaclass_lookup(mixin: type) -> None:
    """Read the logger caches from the namespace of a custom metaclass.

    The default logger is cached on the class under private names. A
    metaclass that overrides ``__getattribute__`` would see a class
    attribute lookup of them and can refuse it, so for a metaclass that
    the package does not know they are read from the namespace of the
    class, as before the perf round (PR85-R16-CLASS-CACHE-LOOKUP).
    """
    seen: list[str] = []

    class Guarded(abc.ABCMeta):
        def __getattribute__(cls, name: str) -> typing.Any:
            """Note every lookup and refuse the logger caches."""
            seen.append(name)
            if name in LOGGER_CACHES:
                raise AttributeError(name)
            return super().__getattribute__(name)

    spam_class: typing.Any = types.new_class(
        'Spam', (mixin,), {'metaclass': Guarded}
    )
    first: object = spam_class.logger
    second: object = spam_class.logger
    instance: typing.Any = spam_class()
    third: object = instance.logger
    assert first is second
    assert first is third
    assert LOGGER_CACHES.isdisjoint(seen)


class RaisingInit:
    """An ``__init__`` descriptor whose ``__get__`` refuses."""

    calls: typing.ClassVar[list[str]] = []

    def __get__(self, instance: object, owner: object = None) -> typing.Any:
        """Refuse to give the initialiser."""
        self.calls.append('__get__')
        raise RuntimeError('init refused')


def python_new_without_arguments(kind: type[object]) -> object:
    """A ``__new__`` in Python that takes no constructor arguments."""
    instance: object = object.__new__(kind)
    return instance


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
@pytest.mark.parametrize(
    ('allocator', 'message'),
    [
        (Rejecting(), 'rejected in the body'),
        (python_new_without_arguments, 'positional argument'),
    ],
    ids=['body', 'call'],
)
def test_new_keeps_its_error_when_the_init_cannot_be_read(
    mixin: type, allocator: typing.Any, message: str
) -> None:
    """Pass on the error of ``__new__`` (PR85-R9-ALLOCATOR).

    An error from the body ends the decision before anything is read, and
    an error at the call stays the error when reading the ``__init__`` of
    the class fails. The ``__get__`` of this ``__init__`` raised and its
    ``RuntimeError`` replaced the ``TypeError``.
    """
    base: type = type('Base', (), {})
    type.__setattr__(base, '__new__', staticmethod(allocator))
    child_class: typing.Any = type(
        'Child', (mixin, base), {'__init__': RaisingInit()}
    )
    RaisingInit.calls.clear()
    with pytest.raises(TypeError, match=message):
        child_class(5)
    if message == 'rejected in the body':
        assert RaisingInit.calls == []


class ExitingInit:
    """An ``__init__`` descriptor whose ``__get__`` exits the process."""

    calls: typing.ClassVar[list[str]] = []

    def __get__(self, instance: object, owner: object = None) -> typing.Any:
        """Refuse to give the initialiser with a ``SystemExit``."""
        self.calls.append('__get__')
        raise SystemExit('init refused')


def python_new_with_a_value(kind: type[object], value: object) -> object:
    """A ``__new__`` in Python that takes one constructor argument."""
    instance: object = object.__new__(kind)
    return instance


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_reads_no_init_descriptor_for_its_decision(mixin: type) -> None:
    """Keep the error of ``__new__`` without running an ``__init__`` hook.

    ``Child(1, 2)`` fails the binding of an allocator that takes one
    value. The decision whether the arguments can be for ``__init__``
    looked ``__init__`` up through ``type.__getattribute__``, which ran
    the ``__get__`` of this descriptor, and its ``SystemExit`` replaced
    the ``TypeError``. In 4.2.2 the retry failed the binding as well and
    the ``TypeError`` came out. The raw ``__init__`` of the class is read
    now, and only the descriptors of functions, ``staticmethod`` and
    ``classmethod`` are looked through (PR85-R15-INIT-ERROR-LOOKUP).
    """
    base: type = type('Base', (), {})
    type.__setattr__(base, '__new__', staticmethod(python_new_with_a_value))
    child_class: typing.Any = type(
        'Child', (mixin, base), {'__init__': ExitingInit()}
    )
    ExitingInit.calls.clear()
    with pytest.raises(TypeError, match='positional argument'):
        child_class(1, 2)
    assert ExitingInit.calls == []


def python_new_of_the_class_only(kind: type[object]) -> object:
    """A ``__new__`` in Python that takes no constructor argument."""
    return object.__new__(kind)


def init_with_a_fixed_value(
    self: typing.Any, fixed: object, value: object
) -> None:
    """Store a fixed value and the constructor argument."""
    self.seen = (fixed, value)


class _InitRecorder:
    """An ``__init__`` without a ``__get__``, which records its call."""

    def __call__(self, instance: typing.Any, *args: object) -> None:
        """Store the arguments on the instance."""
        instance.seen = args


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_retries_for_a_partialmethod_init(mixin: type) -> None:
    """Construct with a ``functools.partialmethod`` ``__init__`` as in 4.2.2.

    The allocator takes only the class, so ``Child(2)`` fails its binding
    and is retried without the argument, which then reaches the
    ``__init__``. Reading the raw ``__init__`` treated the
    ``partialmethod`` as an unknown descriptor and passed the
    ``TypeError`` of the allocator on (PR85-R20-INIT-PARTIALMETHOD). The
    function that it stores decides now.
    """
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    child_class: typing.Any = type(
        'Child',
        (mixin, base),
        {'__init__': functools.partialmethod(init_with_a_fixed_value, 1)},
    )
    assert child_class(2).seen == (1, 2)


@pytest.mark.parametrize(
    'stored', ['builtin', 'no __get__', 'partial', 'staticmethod']
)
@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_retries_for_a_partialmethod_of_any_callable(
    mixin: type, stored: str
) -> None:
    """Retry for what the lookup of a ``partialmethod`` gives, as in 4.2.2.

    The lookup gives the ``_method`` wrapper of ``functools``, written in
    Python, for a builtin, for a callable without a ``__get__`` and for a
    ``functools.partial``, so 4.2.2 retried the allocator for those too,
    and a ``staticmethod`` gives a ``partial`` of the function that it
    wraps (PR85-R20-INIT-PARTIALMETHOD).
    """
    written: io.StringIO = io.StringIO()
    init: object = {
        'builtin': functools.partialmethod(print, 1, file=written),
        'no __get__': functools.partialmethod(_InitRecorder(), 1),
        'partial': functools.partialmethod(
            functools.partial(init_with_a_fixed_value), 1
        ),
        'staticmethod': functools.partialmethod(
            staticmethod(init_with_a_fixed_value), 1
        ),
    }[stored]
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    child_class: typing.Any = type('Child', (mixin, base), {'__init__': init})
    if stored == 'staticmethod':
        # The `partial` of the function gets no instance, as in 4.2.2.
        with pytest.raises(TypeError, match='missing 1 required positional'):
            child_class(2)
        return

    child: typing.Any = child_class(2)
    if stored == 'builtin':
        assert written.getvalue().endswith(' 1 2\n')
    else:
        assert child.seen == (1, 2)


def _takes_a_value(value: object) -> None:
    """An ``__init__`` that a ``staticmethod`` holds, given the value only."""


def _takes_the_class(kind: type, value: object) -> None:
    """An ``__init__`` that a ``classmethod`` holds, given the class."""


def _takes_anything(*args: object) -> None:
    """An ``__init__`` that a ``functools.partial`` holds."""


#: The wrappers of an ``__init__`` that the decision looks through. A
#: ``functools.partial`` binds like a method from Python 3.14 on. On 3.13
#: Python warns when a class calls one as its ``__init__``, and before that
#: it is called without the instance.
_WRAPPED_INITS: list[object] = [
    staticmethod(_takes_a_value),
    classmethod(_takes_the_class),
]
if sys.version_info >= (3, 14):
    _WRAPPED_INITS.append(functools.partial(_takes_anything))


@pytest.mark.parametrize('wrapped', _WRAPPED_INITS)
@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_retries_for_a_wrapped_init(mixin: type, wrapped: object) -> None:
    """Retry the allocator for an ``__init__`` in a known wrapper, as 4.2.2.

    The function that the wrapper holds is written in Python, so the
    arguments that the allocator rejected can be for it
    (PR85-R20-INIT-BINDER-RECEIVER).
    """
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    child_class: typing.Any = type(
        'Child', (mixin, base), {'__init__': wrapped}
    )
    child: object = child_class(2)
    assert type(child) is child_class


class _SubclassedPartialmethod(functools.partialmethod[typing.Any]):
    """A ``functools.partialmethod`` of a class of its own."""


def _partialmethod_init(variant: str, calls: list[str]) -> object:
    """Return a ``partialmethod`` ``__init__`` whose function is not read."""
    if variant == 'subclass':
        return _SubclassedPartialmethod(init_with_a_fixed_value, 1)
    if variant == 'descriptor':
        stored: functools.partialmethod[None] = functools.partialmethod(
            ExitingInit(), 1
        )
        return stored

    method: functools.partialmethod[None] = functools.partialmethod(
        init_with_a_fixed_value, 1
    )
    namespace: dict[str, object] = method.__dict__
    if variant == 'colliding':
        key: colliding.CollidingKey = colliding.colliding_key('func', calls)
        namespace[key] = None
        key.armed = True
    else:
        del namespace['func']
    return method


@pytest.mark.parametrize(
    'variant', ['subclass', 'colliding', 'no func', 'descriptor']
)
@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_keeps_its_error_for_an_unread_partialmethod(
    mixin: type, variant: str
) -> None:
    """Keep the error of ``__new__`` when the wrapped function is not read.

    Only an object of exactly ``functools.partialmethod`` is looked
    through, and only when its namespace holds a ``func`` under keys that
    are all exact ``str``, so no ``__eq__`` of a caller runs. A stored
    descriptor of another type would have its ``__get__`` run by the
    lookup, so it keeps the error as well (PR85-R20-INIT-PARTIALMETHOD).
    """
    calls: list[str] = []
    ExitingInit.calls.clear()
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    child_class: typing.Any = type(
        'Child',
        (mixin, base),
        {'__init__': _partialmethod_init(variant, calls)},
    )
    with pytest.raises(TypeError, match='takes 1 positional argument'):
        child_class(2)
    assert calls == []
    assert ExitingInit.calls == []


class _BorrowedBinder:
    """An ``__init__`` descriptor that borrows the ``__get__`` of another type.

    Its ``__get__`` is the one of ``staticmethod`` or ``classmethod``,
    which refuses an object that is not of its own type, or ``None``. Its
    ``__call__`` is written in Python, so it would count as an initialiser
    that takes the arguments if it were called as it is.
    """

    def __call__(self, *args: object) -> None:
        """Take any arguments."""


@pytest.mark.parametrize('borrowed', ['staticmethod', 'classmethod', 'none'])
@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_keeps_its_error_for_a_borrowed_binder(
    mixin: type, borrowed: str
) -> None:
    """Keep the error of ``__new__`` for an ``__init__`` of a foreign binder.

    A descriptor whose ``__get__`` is the one of ``staticmethod`` matched
    that binder by identity, and the read of its ``__func__`` raised a
    ``TypeError`` of its own in place of the error of the allocator. An
    explicit ``__get__ = None`` counted as no ``__get__`` at all
    (PR85-R20-INIT-BINDER-RECEIVER). The type of the object has to be the
    one of the binder now, and ``None`` is a descriptor that is not known.
    """
    binder: object = {
        'staticmethod': staticmethod.__dict__['__get__'],
        'classmethod': classmethod.__dict__['__get__'],
        'none': None,
    }[borrowed]
    descriptor_class: type = type(
        '_Borrowed', (_BorrowedBinder,), {'__get__': binder}
    )
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    child_class: typing.Any = type(
        'Child', (mixin, base), {'__init__': descriptor_class()}
    )
    with pytest.raises(TypeError, match='takes 1 positional argument'):
        child_class(2)


class _AcceptsAnything:
    """An ``__init__`` without a ``__get__`` that takes any arguments."""

    def __call__(self, *args: object) -> None:
        """Take the arguments and do nothing."""


class _ClassOnlyAllocator:
    """An allocator that takes only the class, by a ``__call__`` in Python."""

    def __call__(self, kind: type[object]) -> object:
        """Return a new instance of ``kind``."""
        return object.__new__(kind)


def _colliding_init(
    form: str, target: str, mixin: type, calls: list[str]
) -> tuple[typing.Any, type]:
    """Return a class whose ``__init__`` lookup meets a colliding key.

    The key collides with ``target`` in the namespace of the class of the
    ``__init__``, of the callable that a ``partialmethod`` ``__init__``
    stores, of the class itself, or of the class of the allocator. The
    class that holds the key is returned as well.
    """
    base: type = type('Base', (), {})
    type.__setattr__(
        base, '__new__', staticmethod(python_new_of_the_class_only)
    )
    if form == 'allocator':
        allocator: type = colliding.make_class(
            'Allocator', (_ClassOnlyAllocator,), {}, target, calls
        )
        type.__setattr__(base, '__new__', staticmethod(allocator()))
        type.__setattr__(base, '__init__', _AcceptsAnything())
        return type('Child', (mixin, base), {}), allocator
    if form == 'class':
        type.__setattr__(base, '__init__', _AcceptsAnything())
        made: typing.Any = colliding.make_class(
            'Child', (mixin, base), {}, target, calls, type(mixin)
        )
        return made, made

    recorder: type = colliding.make_class(
        'Recorder', (_AcceptsAnything,), {}, target, calls
    )
    init: object = recorder()
    if form == 'partialmethod':
        method: functools.partialmethod[None] = functools.partialmethod(init)
        init = method
    child_class: typing.Any = type('Child', (mixin, base), {'__init__': init})
    return child_class, recorder


@pytest.mark.parametrize(
    ('form', 'target'),
    [
        ('partialmethod', '__get__'),
        ('plain', '__get__'),
        ('plain', '__call__'),
        ('class', '__init__'),
        ('allocator', '__call__'),
    ],
)
@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_new_keeps_its_error_for_a_colliding_init_lookup(
    mixin: type, form: str, target: str
) -> None:
    """Keep the error of ``__new__`` when a lookup would meet a hook.

    The ``__init__``, the ``__get__`` of the callable that a
    ``partialmethod`` stores and the ``__call__`` of an ``__init__`` or of
    the allocator were looked up by name in class namespaces, which ran
    the ``__eq__`` of a key with the same hash, code of the caller. Such a
    namespace is not read now and the error of the allocator stays. Where
    the namespace keeps only exact ``str`` keys, as on PyPy, the lookup is
    as in 4.2.2 and the allocator is retried
    (PR85-R21-PARTIALMETHOD-CALLABLE-LOOKUP).
    """
    calls: list[str] = []
    child_class, holder = _colliding_init(form, target, mixin, calls)
    if colliding.has_colliding_key(holder):
        with pytest.raises(TypeError, match='positional argument'):
            child_class(2)
    else:
        assert type(child_class(2)) is child_class
    # Python compares the key itself when it calls the allocator, whose
    # `__call__` it looks up in the same namespace.
    if form != 'allocator':
        assert calls == []


@pytest.mark.parametrize('mixin', [logger.Logged, loguru.Logurud])
def test_logger_lookup_reads_no_namespace_through_a_metaclass(
    mixin: type,
) -> None:
    """Read the namespace of a class without its metaclass.

    For a metaclass that the package does not know, the logger caches are
    read from the namespace of the class, which ``vars`` asked the
    ``__getattribute__`` of the metaclass for. A metaclass that allowed
    that while the caches were filled and refused it later broke
    ``Child.logger`` and every log call, where the reads of the cache
    attributes themselves had worked. The namespace is now read through
    the descriptor of ``type`` (PR85-R17-CLASS-NAMESPACE-HOOK).
    """
    refused: list[bool] = [False]

    class Guarded(abc.ABCMeta):
        def __getattribute__(cls, name: str) -> typing.Any:
            """Refuse ``__dict__`` once ``refused`` says so."""
            if name == '__dict__' and refused[0]:
                raise RuntimeError('namespace refused')
            return super().__getattribute__(name)

    parent_class: typing.Any = types.new_class(
        'Parent', (mixin,), {'metaclass': Guarded}
    )
    child_class: typing.Any = types.new_class('Child', (parent_class,))
    warm: object = child_class.logger
    instance: typing.Any = child_class()
    refused[0] = True
    again: object = child_class.logger
    from_instance: object = instance.logger
    assert again is warm
    assert from_instance is warm
    child_class.info('spam')
    instance.warning('eggs')


def test_log_kwargs_default_body_returns_the_keywords() -> None:
    """Build the keywords of 5.0.0, one ``stacklevel`` up for the caller."""

    class Spam(logger.LoggerBase):
        @classmethod
        def keywords(cls) -> dict[str, typing.Any]:
            """Return what ``_log_kwargs`` builds for a plain call."""
            return cls._log_kwargs(None, False, 1, None)

    assert Spam.keywords() == {
        'exc_info': None,
        'stack_info': False,
        'stacklevel': 2,
        'extra': None,
    }


#: The arguments that come before the message of every log method.
LOG_METHOD_LEADS: dict[str, tuple[object, ...]] = {
    'debug': (),
    'info': (),
    'warning': (),
    'error': (),
    'critical': (),
    'exception': (),
    'log': (logging.WARNING,),
}


@pytest.mark.parametrize('name', list(LOG_METHOD_LEADS))
def test_logged_override_of_log_kwargs_is_called_by_every_method(
    caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """Call a ``_log_kwargs`` override once per record, as 5.0.0 did.

    The log methods pass the keywords themselves when a class keeps the
    ``_log_kwargs`` of ``LoggerBase``. A class with an override of its own
    gets it called with the arguments of 5.0.0, and its ``super()`` call
    still builds a record that names the caller, its line and the extra
    attributes.
    """
    calls: list[tuple[object, ...]] = []

    class Spam(logger.Logged):
        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: typing.Any,
        ) -> dict[str, typing.Any]:
            """Note the call and build the keywords of ``LoggerBase``."""
            calls.append((cls, exc_info, stack_info, stacklevel, extra))
            return super()._log_kwargs(exc_info, stack_info, stacklevel, extra)

    exception: bool = name == 'exception'
    method: typing.Any = getattr(Spam, name)
    extra: dict[str, object] = {'spam': 'eggs'}
    frame: types.FrameType | None = inspect.currentframe()
    assert frame is not None
    with caplog.at_level(logging.DEBUG, logger=Spam.logger.name):
        line: int = frame.f_lineno + 1
        method(*LOG_METHOD_LEADS[name], 'bacon', extra=extra)

    # `exception` adds a frame of its own before Python 3.11.
    frames: int = int(exception and sys.version_info < (3, 11))
    assert calls == [
        (Spam, True if exception else None, False, 1 + frames, extra)
    ]
    records: list[logging.LogRecord] = records_of(caplog, Spam.logger.name)
    assert [(record.funcName, record.lineno) for record in records] == [
        ('test_logged_override_of_log_kwargs_is_called_by_every_method', line)
    ]
    assert vars(records[0])['spam'] == 'eggs'


@pytest.mark.parametrize(
    'base', [logger.LoggerBase, logger.Logged, loguru.Logurud]
)
def test_log_kwargs_is_a_classmethod(base: type) -> None:
    """Keep ``_log_kwargs`` a classmethod at run time, as in 5.0.0 and 4.2.2.

    A staticmethod in its place changed what ``inspect`` reports and took
    away the ``__func__`` of the bound method.
    """
    bound: typing.Any = typing.cast(typing.Any, base)._log_kwargs
    assert inspect.ismethod(bound)
    assert bound.__self__ is base
    assert isinstance(inspect.getattr_static(base, '_log_kwargs'), classmethod)


@pytest.mark.parametrize('name', list(LOG_METHOD_LEADS))
def test_logged_override_calls_the_function_of_log_kwargs(
    caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """Let an override call ``LoggerBase._log_kwargs.__func__``, as 5.0.0.

    The function of the classmethod takes the class first. As a
    staticmethod it had no ``__func__``, so every log call of such a class
    raised ``AttributeError``.
    """

    class Spam(logger.Logged):
        @classmethod
        def _log_kwargs(
            cls,
            exc_info: typing.Any,
            stack_info: bool,
            stacklevel: int,
            extra: typing.Any,
        ) -> dict[str, typing.Any]:
            """Build the keywords of ``LoggerBase`` with a tag of ``cls``."""
            parent: typing.Any = logger.LoggerBase._log_kwargs
            keywords: dict[str, typing.Any] = parent.__func__(
                cls, exc_info, stack_info, stacklevel, extra
            )
            keywords['extra'] = {'tag': cls.__name__}
            return keywords

    method: typing.Any = getattr(Spam, name)
    with caplog.at_level(logging.DEBUG, logger=Spam.logger.name):
        method(*LOG_METHOD_LEADS[name], 'bacon')

    records: list[logging.LogRecord] = records_of(caplog, Spam.logger.name)
    assert [vars(record)['tag'] for record in records] == ['Spam']
    assert records[0].funcName == (
        'test_logged_override_calls_the_function_of_log_kwargs'
    )


def test_logged_keeps_a_bound_log_kwargs_copied_onto_the_class(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log as before when the bound ``_log_kwargs`` is set on the class.

    A class decorator that copies every attribute of ``dir(Logged)`` onto
    the class, as numpy-stl does, stores the bound method itself. It is
    still the ``_log_kwargs`` of ``LoggerBase``.
    """

    class Spam(logger.Logged):
        pass

    name: str = '_log_kwargs'
    setattr(Spam, name, getattr(Spam, name))
    with caplog.at_level(logging.DEBUG, logger=Spam.logger.name):
        Spam.info('bacon', extra={'spam': 'eggs'})

    records: list[logging.LogRecord] = records_of(caplog, Spam.logger.name)
    assert [vars(record)['spam'] for record in records] == ['eggs']
    assert records[0].funcName == (
        'test_logged_keeps_a_bound_log_kwargs_copied_onto_the_class'
    )


def test_logger_lookup_reads_the_class_order_once() -> None:
    """Ask a metaclass for ``__mro__`` as often as 5.0.0 did.

    The first lookup goes past the fast path, which hands the order that
    it read on, so a metaclass that sees every class attribute lookup
    sees the reads of 5.0.0: one ``__mro__`` for the lookup and one for
    the backend of the class.
    """
    seen: list[str] = []

    class Counting(abc.ABCMeta):
        def __getattribute__(cls, name: str) -> typing.Any:
            """Note every lookup of a name that is not of ``abc``."""
            if not name.startswith('_abc') and name not in {
                '__name__',
                '__qualname__',
                '__module__',
            }:
                seen.append(name)
            return super().__getattribute__(name)

    later_class: typing.Any = types.new_class('Later', ())
    spam_class: typing.Any = types.new_class(
        'Spam', (logger.Logged, later_class), {'metaclass': Counting}
    )
    seen.clear()
    first: object = spam_class.logger
    assert seen == [
        'logger',
        '__mro__',
        '_python_utils_backend',
        '__mro__',
        '_create_logger',
        '_Logged__get_name',
    ]
    seen.clear()
    assert spam_class.logger is first
    assert seen == ['logger', '__mro__']


#: Where a class keeps the cache entry of its classes after ``Logged``.
LATER_ENTRY: str = '_python_utils_logger_later'


def reentrant_logger_class(
    later_class: type,
) -> tuple[typing.Any, list[object]]:
    """Return a class whose next ``__mro__`` read looks its logger up.

    The lookup inside the read writes the cache entry of the class after
    the outer lookup read it, so the outer lookup goes past the fast path
    and finds the entry current, as when another thread wrote it. The
    list holds the entry as the inner lookup left it, or ``None`` without
    one.
    """
    armed: list[bool] = [False]
    written: list[object] = []

    class Reentrant(abc.ABCMeta):
        def __getattribute__(cls, name: str) -> typing.Any:
            """Look the logger up once, inside a read of ``__mro__``."""
            if name == '__mro__' and armed[0]:
                armed[0] = False
                type.__getattribute__(cls, 'logger')
                namespace: typing.Any = type.__getattribute__(cls, '__dict__')
                written.append(namespace.get(LATER_ENTRY))
            return super().__getattribute__(name)

    spam_class: typing.Any = types.new_class(
        'Spam', (logger.Logged, later_class), {'metaclass': Reentrant}
    )
    armed[0] = True
    return spam_class, written


def test_logger_lookup_keeps_an_entry_that_turned_current() -> None:
    """Return the default logger from an entry written meanwhile.

    The slow path finds the entry current and holding the logger, so it
    leaves the entry as it is.
    """
    spam_class: typing.Any
    written: list[object]
    spam_class, written = reentrant_logger_class(types.new_class('Later', ()))
    found: object = spam_class.logger
    assert isinstance(found, logging.Logger)
    assert found.name.endswith('.Spam')
    assert len(written) == 1
    assert spam_class.__dict__.get(LATER_ENTRY) is written[0]
    assert spam_class.logger is found


def test_logger_lookup_finds_a_later_logger_with_a_current_entry() -> None:
    """Return the ``logger`` of a later class from an entry written meanwhile.

    The slow path finds the entry current and the ``logger`` in the
    namespace of a class after ``Logged``, as 4.2.2 did, and leaves the
    entry as it is.
    """
    later_class: typing.Any = types.new_class('Later', ())
    later: logging.Logger = logging.getLogger('later')
    later_class.logger = later
    spam_class: typing.Any
    written: list[object]
    spam_class, written = reentrant_logger_class(later_class)
    assert spam_class.logger is later
    assert len(written) == 1
    assert spam_class.__dict__.get(LATER_ENTRY) is written[0]
    assert spam_class.logger is later
