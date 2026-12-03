"""Tests for the decorators in ``python_utils.decorators``."""

import decimal
import inspect
import logging
import math
import typing
from unittest import mock

import pytest

from _python_utils_tests import int_digits, loud, pretend
from python_utils import decorators

T = typing.TypeVar('T')


@pytest.fixture
def random(monkeypatch: pytest.MonkeyPatch) -> mock.MagicMock:
    """Patch ``decorators.random.random`` and return the mock."""
    random_mock = mock.MagicMock()
    monkeypatch.setattr(
        'python_utils.decorators.random.random', random_mock, raising=True
    )
    return random_mock


def test_sample_called(random: mock.MagicMock) -> None:
    """Call the wrapped function when the sampled roll passes."""
    demo_function = mock.MagicMock()
    decorated = decorators.sample(0.5)(demo_function)
    random.return_value = 0.4
    decorated()
    random.return_value = 0.0
    decorated()
    args = [1, 2]
    kwargs = {'1': 1, '2': 2}
    decorated(*args, **kwargs)
    demo_function.assert_called_with(*args, **kwargs)
    assert demo_function.call_count == 3


def test_sample_not_called(random: mock.MagicMock) -> None:
    """Skip the wrapped function when the sampled roll fails."""
    demo_function = mock.MagicMock()
    decorated = decorators.sample(0.5)(demo_function)
    random.return_value = 0.5
    decorated()
    random.return_value = 1.0
    decorated()
    assert demo_function.call_count == 0


def test_sample_leaves_root_logger_alone(
    random: mock.MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skip a call without configuring the root logger."""
    root: logging.Logger = logging.getLogger()
    handlers: list[logging.Handler] = []
    # A root logger without handlers is what an application starts with.
    # `logging.debug()` installs a handler on it, a module logger does not.
    monkeypatch.setattr(root, 'handlers', handlers)
    random.return_value = 1.0

    decorators.sample(0.5)(mock.MagicMock())()

    assert handlers == []


def test_sample_logs_on_module_logger(
    random: mock.MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Report a skipped call on the logger of the module."""
    random.return_value = 1.0

    with caplog.at_level(logging.DEBUG):
        decorators.sample(0.5)(mock.MagicMock())()

    names: list[str] = [record.name for record in caplog.records]
    assert names == ['python_utils.decorators']
    assert 'Skipped execution' in caplog.records[0].getMessage()


@pytest.mark.parametrize(
    'sample_rate',
    [50, 1.5, 1 + 2**-52, float('inf'), -1, -5e-324, float('nan')],
)
def test_sample_rejects_rate_outside_zero_to_one(sample_rate: float) -> None:
    """Raise at decoration for a rate that is not a fraction."""
    with pytest.raises(ValueError, match='sample_rate must be a fraction'):
        decorators.sample(sample_rate)


class _UnequalToItself(float):
    """A float that differs from itself by its own ``!=``, as nan does."""

    def __ne__(self, other: object) -> bool:
        """Claim to differ from everything."""
        return True

    def __eq__(self, other: object) -> bool:
        """Claim to equal nothing, as ``__ne__`` says."""
        return False

    # Defining `__eq__` drops the hash, which a float has.
    __hash__ = float.__hash__


def test_sample_reads_nan_from_the_value() -> None:
    """Accept a rate of a half whose ``!=`` says that it is nan."""
    # 4.2.2 accepted it, and a float is nan by its value alone.
    decorated: typing.Callable[[], int | None] = decorators.sample(
        _UnequalToItself(0.5)
    )(lambda: 1)

    assert callable(decorated)


@pytest.mark.parametrize('sign', [1, -1])
def test_sample_names_rate_beyond_the_digit_limit(sign: int) -> None:
    """Raise the ``ValueError`` of the rate, not one of its conversion."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT):
        # More digits than the interpreter converts to text by default.
        sample_rate: int = sign * 10**5000
        with pytest.raises(ValueError, match='sample_rate must be a fraction'):
            decorators.sample(sample_rate)


@pytest.mark.parametrize('sample_rate', ['NaN', '-NaN', 'sNaN', '-sNaN'])
def test_sample_rejects_decimal_nan_rate(sample_rate: str) -> None:
    """Raise ``ValueError`` for a ``Decimal`` nan, quiet or signalling."""
    # The default context raises `decimal.InvalidOperation` when a nan is
    # compared, which is how the rate is checked.
    assert decimal.getcontext().traps[decimal.InvalidOperation]

    with pytest.raises(ValueError, match='sample_rate must be a fraction'):
        decorators.sample(
            typing.cast(typing.Any, decimal.Decimal(sample_rate))
        )


@pytest.mark.parametrize('sample_rate', ['0.5', None, 1j, [0.5]])
def test_sample_rejects_rate_of_wrong_type(sample_rate: typing.Any) -> None:
    """Raise at decoration, not on the first call, for a non-number."""
    with pytest.raises(TypeError, match='sample_rate must be a number'):
        decorators.sample(sample_rate)


class _FloatingComplex(complex):
    """A complex number that also converts itself to a float."""

    def __float__(self) -> float:
        """Give a rate between 0 and 1 that is not the stored value."""
        return 0.5


@pytest.mark.parametrize(
    'sample_rate',
    [_FloatingComplex(float('nan'), 0), _FloatingComplex(0.5, 0)],
    ids=['nan', 'finite'],
)
def test_sample_rejects_complex_subclass_with_float(
    sample_rate: complex,
) -> None:
    """Raise ``TypeError`` for a complex subclass with ``__float__``.

    A complex rate is refused by its type, before its nan is looked at
    and with the name of the parameter (TIME-R10-04).
    """
    with pytest.raises(TypeError, match='sample_rate must be a number'):
        decorators.sample(typing.cast(typing.Any, sample_rate))


class _AlwaysInRange:
    """Not a number, but between 0 and 1 by its own ordering."""

    def __lt__(self, other: object) -> bool:
        """Claim to be below nothing."""
        return False

    def __le__(self, other: object) -> bool:
        """Claim to be at most anything."""
        return True

    def __gt__(self, other: object) -> bool:
        """Claim to be above nothing."""
        return False

    def __ge__(self, other: object) -> bool:
        """Claim to be at least anything."""
        return True


class _OrderedNumber(_AlwaysInRange):
    """The same ordering, with the conversion of a number."""

    def __float__(self) -> float:
        """Convert to a half."""
        return 0.5

    def __gt__(self, other: object) -> bool:
        """Claim to be above anything, so every call is sampled."""
        return True


def test_sample_rejects_ordered_rate_that_is_no_number() -> None:
    """Raise at decoration for a non-number that passes the range check."""
    with pytest.raises(TypeError, match='sample_rate must be a number'):
        decorators.sample(typing.cast(typing.Any, _AlwaysInRange()))


class _UnorderedNumber:
    """Converts as a number, but has no ordering to check its range."""

    def __float__(self) -> float:
        """Convert to a half."""
        return 0.5


def test_sample_reads_number_without_ordering_by_its_float(
    random: mock.MagicMock,
) -> None:
    """Sample with the float of a number that cannot be compared.

    Revised for TIME-R9-1 (rule R2): the rate is read once, as its float,
    and only that float is compared, so a number without an ordering of
    its own is a rate of 0.5. Round 7 refused it with ``TypeError``.
    """
    demo_function = mock.MagicMock()
    decorated: typing.Callable[[], object] = decorators.sample(
        typing.cast(typing.Any, _UnorderedNumber())
    )(demo_function)
    random.return_value = 0.25
    decorated()
    random.return_value = 0.75
    decorated()

    assert demo_function.call_count == 1


def test_sample_never_asks_the_ordering_of_the_rate(
    random: mock.MagicMock,
) -> None:
    """Compare every call with the float of the rate, not the rate itself.

    Revised for TIME-R9-1 (rule R2): the ``__gt__`` of ``_OrderedNumber``
    claims to be above every draw, and round 7 let every call through on
    it. The float of the rate is 0.5, so a draw of 0.75 skips the call.
    """
    demo_function = mock.MagicMock()
    decorated: typing.Callable[[], object] = decorators.sample(
        typing.cast(typing.Any, _OrderedNumber())
    )(demo_function)
    random.return_value = 0.75
    decorated()
    random.return_value = 0.25
    decorated()

    assert demo_function.call_count == 1


class _CountedRate(float):
    """A float rate that records every comparison and conversion."""

    calls: typing.ClassVar[list[str]] = []

    def __lt__(self, other: object) -> bool:
        """Record the call and compare as usual."""
        _CountedRate.calls.append('__lt__')
        return float.__lt__(self, typing.cast(float, other))

    def __le__(self, other: object) -> bool:
        """Record the call and compare as usual."""
        _CountedRate.calls.append('__le__')
        return float.__le__(self, typing.cast(float, other))

    def __gt__(self, other: object) -> bool:
        """Record the call and compare as usual."""
        _CountedRate.calls.append('__gt__')
        return float.__gt__(self, typing.cast(float, other))

    def __ge__(self, other: object) -> bool:
        """Record the call and compare as usual."""
        _CountedRate.calls.append('__ge__')
        return float.__ge__(self, typing.cast(float, other))

    def __float__(self) -> float:
        """Record the call and convert as usual."""
        _CountedRate.calls.append('__float__')
        return float.__float__(self)


def test_sample_reads_a_float_subclass_by_its_stored_value(
    random: mock.MagicMock,
) -> None:
    """Never ask a float subclass rate to compare or convert (TIME-R9-1)."""
    _CountedRate.calls.clear()
    demo_function = mock.MagicMock()
    decorated: typing.Callable[[], object] = decorators.sample(
        _CountedRate(0.5)
    )(demo_function)
    for draw in (0.25, 0.75, 0.25):
        random.return_value = draw
        decorated()

    assert demo_function.call_count == 2
    assert _CountedRate.calls == []


@pytest.mark.parametrize(
    'sample_rate,calls',
    [
        (0, 0),
        (-0.0, 0),
        (False, 0),
        (5e-324, 1),
        (0.5, 2),
        (decimal.Decimal('0.5'), 2),
        (1 - 2**-53, 2),
        (1, 3),
        (True, 3),
    ],
)
def test_sample_keeps_valid_rates(
    random: mock.MagicMock, sample_rate: typing.Any, calls: int
) -> None:
    """Sample every rate from 0 to 1 as before."""
    demo_function = mock.MagicMock()
    decorated = decorators.sample(sample_rate)(demo_function)
    roll: float
    # The smallest roll, one in the middle and the largest one below 1.
    for roll in (0.0, 0.25, 1 - 2**-53):
        random.return_value = roll
        decorated()

    assert demo_function.call_count == calls


def test_listify_keeps_metadata() -> None:
    """Keep the name, docstring and signature of the decorated function."""

    @decorators.listify(collection=list)
    def numbers(count: int = 3) -> typing.Iterator[int]:
        """Yield ``count`` numbers."""
        yield from range(count)

    assert numbers() == [0, 1, 2]
    assert numbers.__name__ == 'numbers'
    assert numbers.__doc__ == 'Yield ``count`` numbers.'
    assert list(inspect.signature(numbers).parameters) == ['count']


#: A factory for ``listify`` and what it makes of nothing.
EMPTY_COLLECTIONS: list[tuple[typing.Any, typing.Any]] = [
    (str, '()'),
    (len, 0),
    (repr, '()'),
    (list, []),
    (tuple, ()),
    (set, set()),
    (dict, {}),
    (frozenset, frozenset()),
    (bytes, b''),
]


@pytest.mark.parametrize('collection,expected', EMPTY_COLLECTIONS)
def test_listify_empty_result_for_none(
    collection: typing.Callable[[typing.Iterable[typing.Any]], typing.Any],
    expected: typing.Any,
) -> None:
    """Hand the factory an empty collection when the function gives None."""

    @decorators.listify(collection=collection)
    def nothing() -> None:
        """Return ``None``, as a function without a ``return`` does."""

    result: typing.Any = nothing()

    assert result == expected
    assert type(result) is type(expected)


class SomeClass:
    """A sample class with classmethods for wrapping tests."""

    @classmethod
    def some_classmethod(cls, arg: T) -> T:
        """Return the argument unchanged (generic classmethod)."""
        return arg

    @classmethod
    def some_annotated_classmethod(cls, arg: int) -> int:
        """Return the integer argument unchanged."""
        return arg


def test_wraps_classmethod() -> None:
    """Forward calls through a wrapped classmethod."""
    some_class = SomeClass()
    some_class.some_classmethod = mock.MagicMock()  # type: ignore[method-assign]
    wrapped_method = decorators.wraps_classmethod(SomeClass.some_classmethod)(
        some_class.some_classmethod
    )
    wrapped_method(123)
    some_class.some_classmethod.assert_called_with(123)


def test_wraps_annotated_classmethod() -> None:
    """Forward calls through a wrapped annotated classmethod."""
    some_class = SomeClass()
    some_class.some_annotated_classmethod = mock.MagicMock()  # type: ignore[method-assign]
    wrapped_method = decorators.wraps_classmethod(
        SomeClass.some_annotated_classmethod
    )(some_class.some_annotated_classmethod)
    wrapped_method(123)
    some_class.some_annotated_classmethod.assert_called_with(123)


def test_wraps_classmethod_leaves_wrapped_annotations_alone() -> None:
    """Drop ``self`` for the wrapper without touching the wrapped method."""

    def wrapped(self: SomeClass, arg: int) -> int:
        """Return the argument unchanged, as a regular method would."""
        return arg

    def wrapper(cls: type[SomeClass], arg: int) -> int:
        """Return the argument unchanged, as a classmethod would."""
        return arg

    result: typing.Callable[..., int] = decorators.wraps_classmethod(wrapped)(
        wrapper
    )

    assert wrapped.__annotations__ == {
        'self': SomeClass,
        'arg': int,
        'return': int,
    }
    assert result.__annotations__ == {'arg': int, 'return': int}
    assert result.__annotations__ is not wrapped.__annotations__


def test_wraps_classmethod_keeps_wrapper_annotations() -> None:
    """Keep the wrapper's annotations if the wrapped method has none."""

    def wrapped(self: SomeClass, arg: int) -> int:
        """Return the argument unchanged, as a regular method would."""
        return arg

    def wrapper(cls: type[SomeClass], arg: int) -> int:
        """Return the argument unchanged, as a classmethod would."""
        return arg

    # To the interpreter this is a method that was written without
    # annotations. The type checkers still get to see them.
    wrapped.__annotations__ = {}

    result: typing.Callable[..., int] = decorators.wraps_classmethod(wrapped)(
        wrapper
    )

    assert result.__annotations__ == {
        'cls': type[SomeClass],
        'arg': int,
        'return': int,
    }


def test_sample_type_error_writes_no_value_with_its_own_hooks() -> None:
    """Write the rate and its class without their ``repr`` (R9-ERROR-01)."""
    message: str = 'sample_rate must be a number between 0 and 1, not {cls}'
    with pytest.raises(TypeError, match=loud.exactly(message + ': {value}')):
        decorators.sample(loud.value())


class _LoudCallable(loud.Loud):
    """A function of a class that refuses to be written."""

    def __call__(self) -> None:
        """Return nothing."""


def test_listify_error_writes_no_function_with_its_own_hooks() -> None:
    """Write the function without its ``repr`` (R9-ERROR-01)."""
    listified: typing.Callable[[], object] = decorators.listify(
        allow_empty=False
    )(_LoudCallable())
    message: str = '<_LoudCallable object> returned `None` and `allow_empty`'
    with pytest.raises(TypeError, match=loud.exactly(message + ' is `False`')):
        listified()


@pytest.mark.parametrize('base', [int, float])
def test_sample_compares_classes_by_identity(base: type) -> None:
    """Never ask the metaclass of the rate to compare a class."""
    rate: typing.Any = pretend.compared(base)(1)

    assert decorators.sample(rate)(lambda: 'spam')() == 'spam'


def test_sample_reads_a_fraction_rate_once(random: mock.MagicMock) -> None:
    """Keep the rate of a ``Fraction`` read at decoration (TIME-FINAL-04).

    The ``Fraction`` is read into a copy of its own, so a change of its
    stored numerator afterwards does not change the rate of the calls. The
    draw is fixed, and the calls are made before the assertion, so they
    run with assertions disabled as well (TIME-R20-09).
    """
    import fractions

    random.return_value = 0.5
    rate: fractions.Fraction = fractions.Fraction(3, 4)
    sampled: typing.Callable[[], typing.Any] = decorators.sample(
        typing.cast(typing.Any, rate)
    )(lambda: 1)
    object.__setattr__(rate, '_numerator', 0)

    results: list[typing.Any] = [sampled() for _ in range(3)]

    assert results == [1, 1, 1]
    assert random.call_count == 3


def test_sample_compares_a_fraction_rate_without_numbers(
    monkeypatch: pytest.MonkeyPatch, random: mock.MagicMock
) -> None:
    """Check and compare a ``Fraction`` rate without ``numbers`` (TIME-R9-7).

    The comparisons of ``fractions.Fraction`` ask ``numbers.Rational``
    about the other operand, which on a miss of the ``ABCMeta`` cache walks
    every subclass of it, those of the caller included, as PyPy does. The
    rate is checked and compared by its numerator and denominator instead,
    exactly as the ``Fraction`` compared it.
    """
    import abc
    import fractions

    asked: list[type] = []
    check: typing.Any = abc.ABCMeta.__instancecheck__

    def recording(cls: type, instance: object) -> bool:
        if cls.__module__ == 'numbers':
            asked.append(cls)
        result: bool = check(cls, instance)
        return result

    monkeypatch.setattr(abc.ABCMeta, '__instancecheck__', recording)
    rate: typing.Any = fractions.Fraction(1, 3)
    sampled: typing.Callable[[], typing.Any] = decorators.sample(rate)(
        lambda: 1
    )
    results: list[typing.Any] = []
    value: object
    for value in (0.0, 1 / 3, 0.5, 0, float('-inf'), float('inf'), math.nan):
        random.return_value = value
        results.append(sampled())
    random.return_value = 'text'

    with pytest.raises(TypeError):
        sampled()
    assert results == [1, 1, None, 1, 1, None, None]
    assert asked == []
