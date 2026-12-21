"""Tests for the helpers in ``python_utils.exceptions``."""

import typing

import pytest

from python_utils import exceptions


def test_raise_exception_raises_with_the_arguments() -> None:
    """Raise the given class with the given arguments on every call."""
    raise_: typing.Callable[..., None] = exceptions.raise_exception(
        ValueError, 'spam', 'eggs'
    )
    with pytest.raises(ValueError, match='spam') as first:
        raise_()

    with pytest.raises(ValueError, match='spam') as second:
        raise_('ignored', bacon='ignored')

    assert first.value.args == ('spam', 'eggs')
    assert first.value is not second.value


@pytest.mark.parametrize(
    'exception_class', [KeyboardInterrupt, SystemExit, GeneratorExit]
)
def test_raise_exception_accepts_base_exceptions(
    exception_class: type[BaseException],
) -> None:
    """Accept every ``BaseException`` subclass, not only ``Exception``.

    The call is typed, so the type checkers hold the annotation to what
    the function accepts at run time (PR85-R14-EXCEPTION-ANNOTATION).
    """
    raise_: typing.Callable[..., None] = exceptions.raise_exception(
        exception_class
    )
    with pytest.raises(exception_class):
        raise_()


@pytest.mark.parametrize(
    'exception_class', [int, object, 'ValueError', None, ValueError('spam')]
)
def test_raise_exception_rejects_other_classes(
    exception_class: object,
) -> None:
    """Raise ``TypeError`` at once for a class that cannot be raised.

    In 4.2.2 the mistake only showed when the callback fired, as an
    unrelated ``TypeError`` in the place that waited for the exception.
    """
    raiser: typing.Any = exceptions.raise_exception
    with pytest.raises(
        TypeError, match='exception_class is not a BaseException'
    ):
        raiser(exception_class, 5)


def test_raise_exception_checks_the_arguments_when_it_fires() -> None:
    """Leave arguments that the class rejects to the moment it is raised.

    Checking them earlier would run the constructor of the exception one
    extra time.
    """
    calls: list[tuple[object, ...]] = []

    class CountedError(Exception):
        def __init__(self, *args: object) -> None:
            """Record every construction."""
            calls.append(args)
            super().__init__(*args)

    raise_: typing.Callable[..., None] = exceptions.raise_exception(
        CountedError, 'spam'
    )
    assert calls == []
    with pytest.raises(CountedError):
        raise_()

    assert calls == [('spam',)]

    rejected: typing.Callable[..., None] = exceptions.raise_exception(
        ValueError, 'spam', a=1
    )
    # The message is the interpreter's own and differs on PyPy.
    with pytest.raises(TypeError):
        rejected()


class Unshowable:
    """A value whose ``repr`` raises."""

    def __repr__(self) -> str:
        """Fail as a ``__repr__`` of its own can."""
        raise RuntimeError('no repr')


@pytest.mark.parametrize(
    ('value', 'shown'),
    [
        (10**5000, '<int of 16610 bits>'),
        (Unshowable(), '<Unshowable object>'),
    ],
    ids=['digits', 'repr'],
)
def test_raise_exception_class_that_cannot_be_shown(
    value: object, shown: str
) -> None:
    """Raise the ``TypeError`` for a class without a text (PR4-R7-05).

    The message holds the ``repr`` of the value. An int of 5,001 digits
    raised the ``ValueError`` of the digit limit instead, and a
    ``__repr__`` that raises raised its own error. No ``repr`` of the
    caller is called now, so such a value is shown by its type
    (R9-ERROR-01).
    """
    raise_exception: typing.Any = exceptions.raise_exception
    with pytest.raises(TypeError) as caught:
        raise_exception(value, 'spam')

    assert str(caught.value) == (
        f'exception_class is not a BaseException subclass: {shown}'
    )


def test_reraise() -> None:
    """Raise the exception that is being handled again."""
    with pytest.raises(ValueError, match='spam'):
        try:
            int('spam')
        except ValueError:
            exceptions.reraise('ignored', eggs='ignored')

    with pytest.raises(RuntimeError, match='No active exception'):
        exceptions.reraise()


class HostileInt(int):
    """An int whose ``repr`` and ``bit_length`` raise."""

    def __repr__(self) -> str:
        """Fail as a ``__repr__`` of its own can."""
        raise RuntimeError('no repr')

    def bit_length(self) -> int:
        """Fail as an overridden method can."""
        raise RuntimeError('no bit_length')


def test_raise_exception_int_subclass_whose_methods_raise() -> None:
    """Describe an int subclass by the number it stores (PR4-R8-05).

    The formatter caught the error of the ``repr``, then called the
    overridden ``bit_length`` and leaked that error instead of the
    ``TypeError`` about the class. The number is written by ``int``
    itself now (R9-ERROR-01).
    """
    raise_exception: typing.Any = exceptions.raise_exception
    with pytest.raises(TypeError) as caught:
        raise_exception(HostileInt(5))

    assert str(caught.value) == (
        'exception_class is not a BaseException subclass: 5'
    )


def test_raise_exception_message_runs_no_code_of_the_caller() -> None:
    """Show a value whose metaclass intercepts lookups (R9-ERROR-01)."""
    from _python_utils_tests.test_shown import Calls

    calls: Calls = Calls()

    class Meta(type):
        """A metaclass whose lookups record and raise once armed."""

        def __getattribute__(cls, name: str) -> typing.Any:
            if calls.armed:
                calls.names.append(name)
                raise RuntimeError(name)
            return super().__getattribute__(name)

    odd: type = Meta('Odd', (), {'__module__': 'spam'})
    calls.armed = True
    raise_exception: typing.Any = exceptions.raise_exception
    with pytest.raises(TypeError) as caught:
        raise_exception(odd)
    with pytest.raises(TypeError) as instance:
        raise_exception(odd())

    calls.armed = False
    assert str(caught.value) == (
        "exception_class is not a BaseException subclass: <class 'spam.Odd'>"
    )
    assert str(instance.value) == (
        'exception_class is not a BaseException subclass: <Odd object>'
    )
    assert calls.names == []


def test_raise_exception_label_of_a_class_with_a_lying_module() -> None:
    """Label a class by its stored ``__module__`` alone (PR85-R9-ERROR-HOOK).

    The label asked ``isinstance`` whether the stored ``__module__`` is a
    ``str``, which ran the ``__class__`` property of that object.
    """
    calls: list[str] = []

    def refuse(self: object) -> type:
        calls.append('__class__')
        raise RuntimeError('class refused')

    lying: object = type('Lying', (), {'__class__': property(refuse)})()
    invalid: type = type('Invalid', (), {})
    type.__setattr__(invalid, '__module__', lying)
    with pytest.raises(TypeError) as caught:
        exceptions.raise_exception(typing.cast(typing.Any, invalid))
    assert str(caught.value) == (
        "exception_class is not a BaseException subclass: <class 'Invalid'>"
    )
    assert calls == []


def test_shown_is_a_lazy_attribute() -> None:
    """Offer ``exceptions.shown`` as 5.0.0 did, imported on first use.

    5.0.0 imported ``shown`` at the top of the module, so
    ``from python_utils.exceptions import shown`` worked.
    """
    from python_utils import _shown
    from python_utils.exceptions import shown

    assert shown is _shown.shown
    assert exceptions.shown('spam') == "'spam'"
    with pytest.raises(AttributeError, match='no_such_name'):
        _ = typing.cast(typing.Any, exceptions).no_such_name


def test_shown_is_listed_by_dir() -> None:
    """List ``shown`` in ``dir(exceptions)``, as 5.0.0 did."""
    names: list[str] = dir(exceptions)
    assert 'shown' in names
    assert {'raise_exception', 'reraise', '__getattr__'} <= set(names)
    assert names == sorted(names)
