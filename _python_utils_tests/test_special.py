"""Tests for the error message text of ``python_utils._special``."""

import datetime
import decimal
import fractions
import importlib.util
import platform
import sys
import typing

import pytest

import python_utils
from _python_utils_tests import (
    frozen as frozen_classes,
    int_digits,
    pretend,
)
from python_utils import _special, types

#: The pure Python ``datetime`` and ``decimal`` of PyPy read the instance,
#: so a subclass of them is shown by its type there.
PURE_PYTHON: bool = platform.python_implementation() == 'PyPy'


class RecordedError(Exception):
    """Raised by every hook below, which must never run."""


class _Hooked:
    """Mixin whose hooks record every call."""

    calls: typing.ClassVar[types.List[str]] = []

    def __repr__(self) -> str:
        """Record the call and write the value as usual."""
        _Hooked.calls.append('__repr__')
        return super().__repr__()

    def __str__(self) -> str:
        """Record the call and write the value as usual."""
        _Hooked.calls.append('__str__')
        return super().__str__()

    def __getattribute__(self, name: str) -> types.Any:
        """Record the call and look the name up as usual."""
        _Hooked.calls.append(name)
        return object.__getattribute__(self, name)


@pytest.fixture(autouse=True)
def no_hook_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a test in which a hook of a value runs inside ``describe``."""
    describe: types.Callable[[object], str] = _special.describe

    def checked(value: object) -> str:
        """Call ``describe`` and check that no hook ran meanwhile."""
        _Hooked.calls.clear()
        text: str = describe(value)
        assert _Hooked.calls == []
        return text

    monkeypatch.setattr(_special, 'describe', checked)


class HookedInt(_Hooked, int):
    """An int whose hooks raise."""


class HookedBool(int):
    """An int that writes itself as a bool would, which is not used."""

    def __repr__(self) -> str:
        """Pretend to be ``True``."""
        raise RecordedError('__repr__')


class HookedFloat(_Hooked, float):
    """A float whose hooks raise."""


class HookedComplex(_Hooked, complex):
    """A complex number whose hooks raise."""


class HookedStr(_Hooked, str):
    """A str whose hooks raise."""


class HookedBytes(_Hooked, bytes):
    """A bytes value whose hooks raise."""


class HookedBytearray(_Hooked, bytearray):
    """A bytearray whose hooks raise."""


class HookedDecimal(_Hooked, decimal.Decimal):
    """A ``Decimal`` whose hooks raise."""


class HookedFraction(_Hooked, fractions.Fraction):
    """A ``Fraction`` whose hooks raise."""


@pytest.mark.parametrize(
    'value,expected',
    [
        (None, 'None'),
        (True, 'True'),
        (2, '2'),
        (HookedInt(2), '2'),
        (2.5, '2.5'),
        (HookedFloat(2.5), '2.5'),
        (float('nan'), 'nan'),
        (complex(1, 2), '(1+2j)'),
        (HookedComplex(1, 2), '(1+2j)'),
        ('a', "'a'"),
        (HookedStr('a'), "'a'"),
        (b'a', "b'a'"),
        (HookedBytes(b'a'), "b'a'"),
        (bytearray(b'a'), "bytearray(b'a')"),
        (decimal.Decimal('1.50'), "Decimal('1.50')"),
        (decimal.Decimal('sNaN'), "Decimal('sNaN')"),
        (fractions.Fraction(1, 2), 'Fraction(1, 2)'),
        (HookedFraction(-1, 2), 'Fraction(-1, 2)'),
    ],
)
def test_describe_builtin_scalar_by_its_own_method(
    value: object, expected: str
) -> None:
    """Write a built-in scalar, subclass included, by the built-in method."""
    assert _special.describe(value) == expected


def test_describe_bytearray_subclass_by_its_own_method() -> None:
    """Write a bytearray subclass by ``bytearray.__repr__``."""
    # The class name in the text is the one `bytearray.__repr__` writes.
    assert _special.describe(HookedBytearray(b'a')) == bytearray.__repr__(
        HookedBytearray(b'a')
    )


def test_describe_decimal_subclass_without_its_hooks() -> None:
    """Write a ``Decimal`` subclass from its stored value (R13-A)."""
    assert _special.describe(HookedDecimal('1.5')) == "Decimal('1.5')"


#: More digits than the default int string limit allows.
TOO_MANY_DIGITS: int = int_digits.DEFAULT_LIMIT + 1


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_describe_int_too_long_to_write_by_its_size(limit: int) -> None:
    """Write an int beyond the digit limit by its number of bits.

    The limit is set for the test, so ``PYTHONINTMAXSTRDIGITS=0`` does not
    turn the assertions off (TIME-R11-04). Without a limit, as on CPython
    3.10.6 and older, the int is written in full (TIME-G11-02).
    """
    value: int = 10**5000

    with int_digits.int_digit_limit(limit) as limited:
        assert _special.describe(value) == (
            '<int of 16610 bits>' if limited else str(value)
        )
        assert _special.describe(HookedInt(value)) == (
            '<int of 16610 bits>' if limited else str(value)
        )
        assert _special.describe(fractions.Fraction(value, 3)) == (
            '<Fraction with too many digits to show>'
            if limited
            else f'Fraction({value}, 3)'
        )


def test_describe_other_value_by_its_type() -> None:
    """Show a value of any other type by its type, without its hooks."""

    class Other(_Hooked):
        """A value of no built-in type."""

    assert _special.describe(Other()) == (
        '<test_describe_other_value_by_its_type.<locals>.Other object>'
    )


def test_describe_reads_the_qualified_name_past_the_metaclass() -> None:
    """Read the name of the class through ``type``, never its metaclass."""

    class Meta(type):
        """A metaclass whose name and text raise."""

        def __getattribute__(cls, name: str) -> types.Any:
            """Raise instead of naming the class."""
            if name == '__qualname__':
                raise RecordedError(name)
            return super().__getattribute__(name)

        def __repr__(cls) -> str:
            """Raise instead of writing the class."""
            raise RecordedError('__repr__')

    class Named(metaclass=Meta):
        """A class of that metaclass."""

    assert _special.describe(Named()) == (
        '<test_describe_reads_the_qualified_name_past_the_metaclass'
        '.<locals>.Named object>'
    )
    assert _special.describe_type(Named) == (
        "<class '_python_utils_tests.test_special."
        'test_describe_reads_the_qualified_name_past_the_metaclass'
        ".<locals>.Named'>"
    )


#: A zone of the exact class ``datetime.timezone``, with a name.
NAMED_ZONE: datetime.timezone = datetime.timezone(
    datetime.timedelta(hours=1), 'Spam'
)


@pytest.mark.parametrize(
    'value',
    [
        datetime.date(2000, 1, 2),
        datetime.time(3, 4),
        datetime.time(3, 4, 5),
        datetime.time(3, 4, 0, 6),
        datetime.time(3, 4, fold=1),
        datetime.time(3, 4, tzinfo=datetime.timezone.utc),
        datetime.datetime(2000, 1, 2),
        datetime.datetime(2000, 1, 2, 3, 4, 5),
        datetime.datetime(2000, 1, 2, 3, 4, 0, 6),
        datetime.datetime(2000, 1, 2, 3, 4, fold=1),
        datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone.utc),
        datetime.datetime(2000, 1, 2, tzinfo=NAMED_ZONE),
        datetime.timedelta(0),
        datetime.timedelta(seconds=1),
        datetime.timedelta(days=-1, microseconds=3),
        datetime.timedelta.min,
    ],
)
def test_describe_date_and_time_as_their_repr(value: object) -> None:
    """Write dates, times and timedeltas as their own ``repr`` does."""
    assert _special.describe(value) == repr(value)


class HookedDatetime(_Hooked, datetime.datetime):
    """A datetime whose hooks raise."""


class HookedDate(_Hooked, datetime.date):
    """A date whose hooks raise."""


class HookedTime(_Hooked, datetime.time):
    """A time whose hooks raise."""


class HookedTimedelta(_Hooked, datetime.timedelta):
    """A timedelta whose hooks raise."""


@pytest.mark.parametrize(
    'value,expected',
    [
        (
            HookedDatetime(2000, 1, 2, 3, 4, 5, fold=1),
            'HookedDatetime(2000, 1, 2, 3, 4, 5, fold=1)',
        ),
        (HookedDate(2000, 1, 2), 'HookedDate(2000, 1, 2)'),
        (HookedTime(3, 4), 'HookedTime(3, 4)'),
        (HookedTimedelta(seconds=2), 'HookedTimedelta(seconds=2)'),
    ],
)
def test_describe_date_subclass_without_its_hooks(
    value: object, expected: str
) -> None:
    """Read a subclass by the built-in fields, or show it by its type."""
    if PURE_PYTHON:
        # The fields are properties that read the instance there.
        expected = f'<{type(value).__qualname__} object>'

    assert _special.describe(value) == expected


class HookedZone(_Hooked, datetime.tzinfo):
    """A zone whose ``repr`` and offset raise."""

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.NoReturn:
        """Raise instead of giving an offset."""
        _Hooked.calls.append('utcoffset')
        raise RecordedError('utcoffset')

    def dst(self, dt: types.Optional[datetime.datetime]) -> types.NoReturn:
        """Raise instead of giving a daylight saving offset."""
        _Hooked.calls.append('dst')
        raise RecordedError('dst')

    def tzname(self, dt: types.Optional[datetime.datetime]) -> types.NoReturn:
        """Raise instead of giving a name."""
        _Hooked.calls.append('tzname')
        raise RecordedError('tzname')


def test_describe_never_asks_the_zone() -> None:
    """Show a zone of another class by its type, without asking it."""
    value: datetime.datetime = datetime.datetime(
        2000, 1, 2, tzinfo=HookedZone()
    )

    assert _special.describe(value) == (
        'datetime.datetime(2000, 1, 2, 0, 0, tzinfo=<HookedZone object>)'
    )


class HookedName(str):
    """A zone name whose hooks record their calls."""

    def __repr__(self) -> str:
        """Record the call and raise."""
        _Hooked.calls.append('name.__repr__')
        raise RecordedError('__repr__')


class HookedOffset(datetime.timedelta):
    """A zone offset whose hooks record their calls."""

    def __repr__(self) -> str:
        """Record the call and raise."""
        _Hooked.calls.append('offset.__repr__')
        raise RecordedError('__repr__')


def test_describe_zone_from_its_offset_and_name() -> None:
    """Write a ``datetime.timezone`` from what it stores, by the recipes."""
    zone: datetime.timezone = datetime.timezone(
        HookedOffset(hours=1), HookedName('Spam')
    )
    value: datetime.time = datetime.time(3, 4, tzinfo=zone)

    assert _special.describe(value) == (
        'datetime.time(3, 4, tzinfo=datetime.timezone('
        "<HookedOffset object>, 'Spam'))"
    )


class HookedList(_Hooked, types.List[types.Any]):
    """A list whose hooks raise."""


class HookedDict(_Hooked, types.Dict[types.Any, types.Any]):
    """A dict whose hooks raise."""


def test_describe_container_item_by_item() -> None:
    """Write a list, tuple or dict by its items, never by its ``repr``."""
    value: HookedList = HookedList([1, 'a', (2,), (), HookedDict({3: [4]})])

    # The list in the dict is a third level, shown as its brackets.
    assert _special.describe(value) == "[1, 'a', (2,), (), {3: [...]}]"


def test_describe_cyclic_list() -> None:
    """Write a list that contains itself once."""
    value: types.List[types.Any] = [1]
    value.append(value)

    assert _special.describe(value) == '[1, [...]]'


def test_describe_shared_lists_once() -> None:
    """Write a chain of lists that each refer twice to the next once."""
    # Eighteen levels: `repr` writes 2**18 copies of the innermost list,
    # which a test can still wait for.
    value: types.List[types.Any] = [0]
    for _ in range(18):
        value = [value, value]

    assert _special.describe(value) == '[[[...], [...]], [...]]'


def test_describe_container_within_its_budget() -> None:
    """Stop at eight items, at two levels and at 200 characters."""
    assert _special.describe(list(range(20))) == (
        '[0, 1, 2, 3, 4, 5, 6, 7, ...]'
    )
    assert _special.describe(((((1,),),),)) == '(((...),),)'
    long: str = 'a' * 150
    assert _special.describe([long, 'b' * 60]) == f"['{long}', ...]"
    assert _special.describe(('a' * 500,)) == '(...)'
    # An int of 301 digits is measured by its bits and never written.
    assert _special.describe([10**300, 1]) == '[...]'
    # A float is written before it is measured, and left out whole when its
    # text does not fit, instead of being cut in its middle (TIME-R20-08).
    text: str = _special.describe(['a' * 190, 0.1 + 0.2])
    assert text == "['" + 'a' * 190 + "', ...]"


def test_describe_shows_a_value_by_type_when_its_recipe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to the type when writing a value fails."""

    def fail(value: object) -> types.NoReturn:
        """Fail as a recipe might."""
        raise RecordedError('recipe')

    monkeypatch.setattr(_special, '_builtin_text', fail)

    assert _special.describe(2) == '<int object>'


def test_describe_shows_object_when_the_name_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to ``<object>`` when even the name of the class fails."""

    def fail(cls: type) -> types.NoReturn:
        """Fail to read a name."""
        raise RecordedError('__qualname__')

    monkeypatch.setattr(_special, '_read_qualname', fail)

    assert _special.describe(object()) == '<object>'


def test_describe_type_falls_back_to_the_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Show a class by its type when even ``type.__repr__`` fails."""

    def fail(cls: type) -> types.NoReturn:
        """Fail to write a class."""
        raise RecordedError('__repr__')

    monkeypatch.setattr(_special, '_type_repr', fail)

    assert _special.describe_type(int) == '<type object>'


def test_describe_without_datetime_or_fractions_imported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Need neither module before a value of theirs can exist."""
    monkeypatch.delitem(sys.modules, 'datetime')
    monkeypatch.delitem(sys.modules, 'fractions')

    assert _special.describe(object()) == '<object object>'


class HookedLength(str):
    """A str whose length records the call."""

    def __len__(self) -> int:
        """Record the call and give the length as usual."""
        _Hooked.calls.append('__len__')
        return str.__len__(self)


def test_describe_measures_a_string_by_its_own_length() -> None:
    """Never ask a string in a container for its own ``__len__``."""
    assert _special.describe([HookedLength('a' * 300)]) == '[...]'


class _IndexOnly:
    """A number that converts through ``__index__`` alone."""

    def __index__(self) -> int:
        """Return three."""
        return 3


class _FloatOnly:
    """A number that converts through ``__float__``, here to nan."""

    def __float__(self) -> float:
        """Return nan."""
        return float('nan')


class _BadFloat:
    """A number whose ``__float__`` refuses."""

    def __float__(self) -> float:
        """Refuse to convert."""
        raise TypeError('no float')


@pytest.mark.parametrize(
    'value,expected',
    [
        (True, 1),
        (HookedInt(2), 2),
        (HookedFloat(2.5), 2.5),
        (HookedComplex(1, 2), complex(1, 2)),
        (decimal.Decimal('1.50'), decimal.Decimal('1.50')),
        (HookedDecimal('1.50'), decimal.Decimal('1.50')),
        (fractions.Fraction(1, 2), fractions.Fraction(1, 2)),
        (HookedFraction(1, 2), fractions.Fraction(1, 2)),
        (_IndexOnly(), 3),
    ],
)
def test_snapshot_reads_the_stored_value(
    value: object, expected: object
) -> None:
    """Read a number once, as the plain value of its built-in type."""
    _Hooked.calls.clear()
    number: object = _special.snapshot(value)

    assert number == expected
    assert type(number) is type(expected)
    if not PURE_PYTHON:
        # The pure Python `Decimal` of PyPy reads the instance to copy it.
        assert _Hooked.calls == []


def test_snapshot_converts_another_number_once() -> None:
    """Convert a number of another type through ``float()``."""
    assert _special.is_nan(_special.snapshot(_FloatOnly()))


@pytest.mark.parametrize(
    'value,expected',
    [
        (float('nan'), True),
        (HookedFloat('nan'), True),
        (decimal.Decimal('sNaN'), True),
        (complex(float('nan'), 0), True),
        (complex(0, float('nan')), True),
        (complex(1, 0), False),
        (fractions.Fraction(1, 2), False),
        (_FloatOnly(), True),
        (_IndexOnly(), False),
        (_BadFloat(), False),
        ('nan', False),
    ],
)
def test_is_nan_by_type(value: object, expected: bool) -> None:
    """Tell nan by the type of the value, never by comparing it."""
    assert _special.is_nan(value) is expected


def test_type_has_skips_the_metaclass() -> None:
    """Look a method up in the namespaces, never through the metaclass."""

    class Meta(type):
        """A metaclass that pretends every class converts."""

        def __getattr__(cls, name: str) -> object:
            """Pretend to have every attribute."""
            return None

    class Plain(metaclass=Meta):
        """A class without any conversion."""

    assert hasattr(Plain, '__float__')
    assert not _special.type_has(Plain, '__float__')
    assert not _special.converts_as_number(Plain())


def test_describe_rechecks_the_budget_between_key_and_value() -> None:
    """Leave out a dict item whose value no longer fits after its key."""
    # The key leaves too little room for the value, so the item does not
    # fit, and a container whose first item does not fit is its brackets.
    assert _special.describe({'k' * 190: 'v' * 150}) == '{...}'
    assert _special.describe({1: 2, 'k' * 180: 'v' * 30}) == '{1: 2, ...}'


def _written(monkeypatch: pytest.MonkeyPatch) -> types.List[object]:
    """Record every scalar that ``describe`` writes, as a list."""
    written: types.List[object] = []
    write: types.Callable[[object], types.Optional[str]] = vars(_special)[
        '_builtin_text'
    ]

    def recorded(value: object) -> types.Optional[str]:
        """Record the value, then write it as usual."""
        written.append(value)
        return write(value)

    monkeypatch.setattr(_special, '_builtin_text', recorded)
    return written


def _nines(count: int, exponent: types.Union[int, str]) -> decimal.Decimal:
    """Return a ``Decimal`` of ``count`` nines, ``'n'`` for a nan payload.

    It is made from its digits, because the pure Python ``decimal`` of PyPy
    converts text through an int, under the int string limit.
    """
    digits: types.Tuple[int, ...] = (9,) * count
    parts: types.Any = (0, digits, exponent)
    return decimal.Decimal(parts)


#: A digit count far beyond any label, and below the int string limit.
_MANY_DIGITS: int = 4000


@pytest.mark.parametrize(
    'value',
    [
        10**_MANY_DIGITS,
        -(10**_MANY_DIGITS),
        _nines(1_000_000, 0),
        _nines(1_000_000, 'n'),
        fractions.Fraction(10**_MANY_DIGITS, 3),
        fractions.Fraction(3, 10**_MANY_DIGITS),
        'x' * 1_000_000,
        b'x' * 1_000_000,
    ],
    ids=[
        'int',
        'negative int',
        'Decimal',
        'Decimal nan payload',
        'Fraction numerator',
        'Fraction denominator',
        'str',
        'bytes',
    ],
)
def test_describe_leaves_out_a_long_scalar_unwritten(
    value: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measure a scalar in a container before it is written at all."""
    written: types.List[object] = _written(monkeypatch)
    text: str = "['" + 'a' * 150 + "', ...]"

    assert _special.describe(['a' * 150, value]) == text
    assert _special.describe({1: 2, 'a': value}) == '{1: 2, ...}'
    assert _special.describe([value]) == '[...]'
    # Writing the scalar would take as long as its digits.
    assert all(item is not value for item in written)


@pytest.mark.parametrize(
    'value,expected',
    [
        (12345, '[12345]'),
        (decimal.Decimal('1.5E+999'), "[Decimal('1.5E+999')]"),
        (fractions.Fraction(10**40, 3), f'[Fraction({10**40}, 3)]'),
    ],
)
def test_describe_writes_a_short_scalar_in_a_container(
    value: object, expected: str
) -> None:
    """Write a scalar that fits in full, as before."""
    assert _special.describe([value]) == expected


@pytest.mark.parametrize(
    'value',
    [
        datetime.datetime(2000, 1, 2, 3, 4, fold=1, tzinfo=NAMED_ZONE),
        datetime.time(3, 4, fold=1, tzinfo=NAMED_ZONE),
        datetime.datetime(2000, 1, 2, 0, 0, 5, fold=1),
    ],
)
def test_describe_writes_fold_and_zone_in_the_order_of_repr(
    value: object,
) -> None:
    """Write ``fold`` and ``tzinfo`` in the order the ``repr`` writes them."""
    assert _special.describe(value) == repr(value)


def _pure_datetime() -> types.Any:
    """Return a fresh pure Python ``datetime`` module, as PyPy has it."""
    spec: types.Any = importlib.util.find_spec('datetime')
    module: types.Any = importlib.util.module_from_spec(spec)
    modules: types.Any = sys.modules
    with pytest.MonkeyPatch.context() as patch:
        # `None` in `sys.modules` makes the import of the C module fail.
        patch.setitem(modules, '_datetime', None)
        spec.loader.exec_module(module)
    return module


class HookedFold(int):
    """A fold whose truth records the call."""

    def __bool__(self) -> bool:
        """Record the call and raise."""
        _Hooked.calls.append('fold.__bool__')
        raise RecordedError('__bool__')


class HookedField(int):
    """A field whose truth records the call."""

    def __bool__(self) -> bool:
        """Record the call and raise."""
        _Hooked.calls.append('field.__bool__')
        raise RecordedError('__bool__')


def test_describe_reads_a_pure_python_fold_without_its_truth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never ask a stored fold or field of the pure ``datetime`` its truth."""
    pure: types.Any = _pure_datetime()
    monkeypatch.setitem(sys.modules, 'datetime', pure)
    # The pure Python `datetime` stores an int subclass as it is given.
    value: object = pure.datetime(
        2000, 1, 2, 3, 4, HookedField(0), HookedField(0), fold=HookedFold(1)
    )
    clock: object = pure.time(3, 4, HookedField(5), fold=HookedFold(0))

    assert _special.describe(value) == (
        'datetime.datetime(2000, 1, 2, 3, 4, fold=1)'
    )
    assert _special.describe(clock) == 'datetime.time(3, 4, 5)'
    assert _special.describe(
        pure.datetime(2000, 1, 2, fold=1, tzinfo=pure.timezone.utc)
    ) == (
        'datetime.datetime(2000, 1, 2, 0, 0, '
        'tzinfo=datetime.timezone.utc, fold=1)'
    )


def _long_class(base: type, length: int) -> type:
    """Return a subclass of ``base`` with a qualified name of ``length``."""
    name: str = 'C' * length
    return type(name, (base,), {'__qualname__': name})


#: A name far longer than any label.
_LONG_NAME: int = 1_000_000


def _zone(name: str, offset: datetime.timedelta) -> datetime.timezone:
    """Return a ``datetime.timezone`` with that name and offset."""
    return datetime.timezone(offset, name)


@pytest.mark.parametrize(
    'value',
    [
        datetime.datetime(
            2000, 1, 2, tzinfo=_zone('x' * 10_000_000, datetime.timedelta())
        ),
        datetime.time(
            3, 4, tzinfo=_zone('x' * 10_000_000, datetime.timedelta())
        ),
        datetime.time(
            3,
            4,
            tzinfo=_zone(
                'x', _long_class(datetime.timedelta, _LONG_NAME)(hours=1)
            ),
        ),
        datetime.time(3, 4, tzinfo=_long_class(datetime.tzinfo, _LONG_NAME)()),
        _long_class(datetime.date, _LONG_NAME)(2000, 1, 2),
        _long_class(datetime.timedelta, _LONG_NAME)(1),
        _long_class(object, _LONG_NAME)(),
        _long_class(bytearray, _LONG_NAME)(b'a'),
    ],
    ids=[
        'zone name of a datetime',
        'zone name of a time',
        'zone offset class',
        'zone class',
        'date class',
        'timedelta class',
        'object class',
        'bytearray class',
    ],
)
def test_describe_leaves_out_a_long_composite_unwritten(
    value: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measure the names in an item before any of them is written."""
    written: types.List[object] = []
    for name in ('_date_text', 'type_label'):
        write: types.Callable[[object], types.Optional[str]] = vars(_special)[
            name
        ]

        def recorded(
            item: object,
            write: types.Callable[[object], types.Optional[str]] = write,
        ) -> types.Optional[str]:
            """Record the value, then write it as usual."""
            written.append(item)
            return write(item)

        monkeypatch.setattr(_special, name, recorded)

    assert _special.describe([value]) == '[...]'
    assert _special.describe({1: 2, 'a': value}) == '{1: 2, ...}'
    assert all(item is not value for item in written)


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_describe_fraction_with_too_many_digits_as_before(limit: int) -> None:
    """Write a ``Fraction`` CPython cannot write as 4.2.2 did.

    Without a limit, as on CPython 3.10.6 and older, it is written in full
    (TIME-G11-02).
    """
    huge: int = 10**TOO_MANY_DIGITS

    with int_digits.int_digit_limit(limit) as limited:
        assert _special.describe(fractions.Fraction(huge, 3)) == (
            '<Fraction with too many digits to show>'
            if limited
            else f'Fraction({huge}, 3)'
        )
        assert _special.describe(HookedFraction(3, huge)) == (
            '<HookedFraction with too many digits to show>'
            if limited
            else f'Fraction(3, {huge})'
        )


def test_describe_short_dates_in_a_container() -> None:
    """Write dates and times without a zone, or in UTC, in a container."""
    value: types.List[object] = [
        datetime.datetime(2000, 1, 2),
        datetime.time(3, 4, tzinfo=datetime.timezone.utc),
        datetime.time(3, 4, tzinfo=datetime.timezone(datetime.timedelta(0))),
        datetime.date(2000, 1, 2),
    ]

    assert _special.describe(value) == repr(value)


def test_describe_a_value_that_cannot_be_measured() -> None:
    """Write an item whose parts cannot be read, by its type."""
    # A `Fraction` that was never initialised has no numerator to read.
    empty: object = object.__new__(fractions.Fraction)

    assert _special.describe([empty]) == '[<Fraction object>]'


@pytest.mark.parametrize(
    'value',
    [
        datetime.datetime(
            2000, 1, 2, tzinfo=datetime.timezone(datetime.timedelta(hours=1))
        ),
        datetime.time(
            3, tzinfo=datetime.timezone(datetime.timedelta(hours=-1), 'X')
        ),
    ],
)
def test_describe_zone_as_it_was_made(value: object) -> None:
    """Write a zone with a name only if it was made with one, as ``repr``."""
    assert _special.describe(value) == repr(value)


def test_describe_decimal_subclass_in_a_container() -> None:
    """Measure and write a ``Decimal`` subclass in a container (R13-A)."""
    assert _special.describe([HookedDecimal('1.5')]) == "[Decimal('1.5')]"


class HookedText(str):
    """A class name whose hooks record their calls.

    They do not raise, because pytest writes the class name of a value in
    its report of a failure.
    """

    def __format__(self, spec: str) -> str:
        """Record the call and format as usual."""
        _Hooked.calls.append('name.__format__')
        return str.__format__(self, spec)

    def __str__(self) -> str:
        """Record the call and copy as usual."""
        _Hooked.calls.append('name.__str__')
        return str.__getitem__(self, slice(None))

    def __len__(self) -> int:
        """Record the call and give no length."""
        _Hooked.calls.append('name.__len__')
        return 0

    def __iter__(self) -> types.Iterator[str]:
        """Record the call and give nothing."""
        _Hooked.calls.append('name.__iter__')
        return iter(())


def _named(base: type, name: str) -> type:
    """Return a subclass of ``base`` named by a ``HookedText``."""
    cls: type = type(str.__str__(name), (base,), {})
    cls.__name__ = HookedText(name)
    cls.__qualname__ = HookedText(name)
    return cls


@pytest.mark.parametrize(
    'value,expected',
    [
        (_named(object, 'Spam')(), '<Spam object>'),
        (_named(datetime.timedelta, 'Spam')(1), 'Spam(days=1)'),
    ],
    ids=['object', 'timedelta'],
)
def test_describe_copies_a_class_name_without_its_hooks(
    value: object, expected: str
) -> None:
    """Copy a class name of a ``str`` subclass by the methods of ``str``."""
    if PURE_PYTHON and _special.is_a(value, datetime.timedelta):
        # The fields are properties that read the instance there.
        expected = '<Spam object>'

    assert _special.describe(value) == expected
    assert type(_special.describe(value)) is str


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_describe_copies_a_fraction_class_name_without_its_hooks(
    limit: int,
) -> None:
    """Copy the class name of a ``Fraction`` beyond the digit limit.

    The name is only written when the limit stops the value itself, so
    without a limit, as on CPython 3.10.6 and older, the value is written
    in full (TIME-G11-02).
    """
    huge: int = 10**TOO_MANY_DIGITS
    value: object = _named(fractions.Fraction, 'Spam')(huge)

    with int_digits.int_digit_limit(limit) as limited:
        expected: str = (
            '<Spam with too many digits to show>'
            if limited
            else f'Fraction({huge}, 1)'
        )
        assert _special.describe(value) == expected
        assert type(_special.describe(value)) is str


def test_describe_class_reads_its_names_without_their_hooks() -> None:
    """Write a class whose module and qualified name are ``str`` subclasses."""
    cls: type = _named(object, 'Spam')
    cls.__module__ = HookedText('eggs')
    _Hooked.calls.clear()

    text: str = _special.describe_class(cls())

    assert text == "<class 'eggs.Spam'>"
    assert type(text) is str
    assert _Hooked.calls == []


def test_plain_number_compares_classes_by_identity() -> None:
    """Never ask the metaclass of a value to compare or hash its class."""
    value: object = pretend.compared(int)(2)

    number: object = _special.plain_number(value)

    assert number == 2
    assert type(number) is int


@pytest.fixture
def pure_decimal(monkeypatch: pytest.MonkeyPatch) -> types.Any:
    """Give ``_special`` the pure Python ``decimal``, as PyPy has it."""
    import _pydecimal

    monkeypatch.setattr(_special, 'decimal', _pydecimal)
    return _pydecimal


@pytest.mark.parametrize(
    'text',
    [
        '1.5',
        '-0',
        '0.000001',
        '0.0000001',
        '123E+5',
        '-1.23E-10',
        '1E+999999',
        '1E-999999',
        '100',
        'NaN',
        '-NaN123',
        'sNaN',
        '-sNaN7',
        'Infinity',
        '-Infinity',
    ],
)
def test_describe_pure_decimal_from_its_fields(
    pure_decimal: types.Any, text: str
) -> None:
    """Write a pure Python ``Decimal`` from its four fields (R13-A).

    The text is the one the C ``decimal`` writes for the same value in the
    default context, and no method of the value or of a context is asked.
    """
    value: types.Any = pure_decimal.Decimal(text)
    expected: str = repr(decimal.Decimal(text))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pure_decimal.Decimal, '__str__', _refuse)
        patch.setattr(pure_decimal.Decimal, '__repr__', _refuse)
        patch.setattr(pure_decimal, 'getcontext', _refuse)
        assert _special.describe(value) == expected


def _refuse(*args: types.Any, **kwargs: types.Any) -> types.NoReturn:
    """Fail the test when called."""
    raise AssertionError('called')


@pytest.mark.parametrize(
    'name,stored',
    [
        ('_int', HookedText('15')),
        ('_int', '1x'),
        ('_int', ''),
        ('_exp', True),
        ('_exp', 10**6),
        ('_exp', -(10**6)),
        pytest.param('_exp', 10**5000, id='_exp-past-the-int-limit'),
        ('_exp', 'x'),
        ('_sign', 2),
        ('_sign', True),
        ('_is_special', 1),
    ],
)
def test_describe_pure_decimal_with_odd_fields_by_its_type(
    pure_decimal: types.Any, name: str, stored: object
) -> None:
    """Show a pure Python ``Decimal`` by its type for odd fields (R13-A)."""
    value: types.Any = pure_decimal.Decimal('-1.5')
    object.__setattr__(value, name, stored)
    _Hooked.calls.clear()

    assert _special.describe(value) == '<Decimal object>'
    assert _Hooked.calls == []


def test_describe_pure_decimal_without_its_fields(
    pure_decimal: types.Any,
) -> None:
    """Show a pure ``Decimal`` whose slots were never set by its type."""
    value: types.Any = object.__new__(pure_decimal.Decimal)

    assert _special.describe(value) == '<Decimal object>'
    assert _special.describe([value]) == '[<Decimal object>]'


def test_describe_pure_decimal_special_with_an_int_exponent(
    pure_decimal: types.Any,
) -> None:
    """Show a special pure ``Decimal`` with an int exponent by its type."""
    value: types.Any = pure_decimal.Decimal('NaN')
    object.__setattr__(value, '_exp', 0)

    assert _special.describe(value) == '<Decimal object>'


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_describe_pure_decimal_over_the_digit_budget(
    pure_decimal: types.Any, limit: int
) -> None:
    """Show a pure ``Decimal`` with too many digits by its type (R13-A).

    Without a limit, as on CPython 3.10.6 and older, its digits are written
    from its fields (TIME-G11-02).
    """
    digits: str = '9' * TOO_MANY_DIGITS
    value: types.Any = pure_decimal.Decimal('1')
    object.__setattr__(value, '_int', digits)

    with int_digits.int_digit_limit(limit) as limited:
        assert _special.describe(value) == (
            '<Decimal object>' if limited else f"Decimal('{digits}')"
        )


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
@pytest.mark.parametrize('kind', ['NaN', 'sNaN'])
def test_describe_pure_decimal_nan_over_the_digit_budget(
    pure_decimal: types.Any, limit: int, kind: str
) -> None:
    """Show a pure ``Decimal`` nan with a long payload by its type.

    The digit budget holds for the payload of a quiet and a signalling nan
    as it does for a finite coefficient: past the limit the value is shown
    by its type and its payload is never written (TIME-FINAL-06).
    """
    digits: str = '9' * TOO_MANY_DIGITS
    value: types.Any = pure_decimal.Decimal(kind)
    object.__setattr__(value, '_int', digits)

    with int_digits.int_digit_limit(limit) as limited:
        assert _special.describe(value) == (
            '<Decimal object>' if limited else f"Decimal('{kind}{digits}')"
        )


def test_describe_pure_decimal_without_the_setting(
    pure_decimal: types.Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write a pure ``Decimal`` where the int string limit does not exist.

    CPython 3.10.6 and older have no ``sys.get_int_max_str_digits``, and so
    no limit: the value is written from its fields, all its digits included,
    instead of being shown by its type (TIME-G11-06).
    """
    digits: str = '9' * TOO_MANY_DIGITS
    long_value: types.Any = pure_decimal.Decimal('1')
    object.__setattr__(long_value, '_int', digits)
    int_digits.without_the_setting(monkeypatch)

    assert _special.describe(pure_decimal.Decimal('1.5')) == "Decimal('1.5')"
    assert _special.describe(long_value) == f"Decimal('{digits}')"


def test_describe_pure_decimal_subclass_from_its_fields(
    pure_decimal: types.Any,
) -> None:
    """Write a subclass of the pure ``Decimal`` from its fields as well."""
    subclass: type = type('Spam', (pure_decimal.Decimal,), {})
    value: types.Any = subclass('2.5')

    assert _special.describe(value) == "Decimal('2.5')"


def test_fraction_of_another_load(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recognise a ``Fraction`` of any load of ``fractions`` (R13-B)."""
    value: types.Any = pretend.other_fractions().Fraction(1, 3)
    assert type(value) is not fractions.Fraction

    assert _special.describe(value) == 'Fraction(1, 3)'
    assert _special.describe([value]) == '[Fraction(1, 3)]'
    copy: object = _special.snapshot(value)
    assert type(copy) is fractions.Fraction
    assert copy == fractions.Fraction(1, 3)
    assert type(_special.plain_number(value)) is fractions.Fraction
    assert not _special.is_nan(value)
    # Not even an import of `fractions` is needed to recognise it.
    monkeypatch.delitem(sys.modules, 'fractions')
    assert _special.describe(value) == 'Fraction(1, 3)'


def test_fraction_without_asking_its_metaclass() -> None:
    """Recognise a ``Fraction`` without hashing its class (R13-B)."""
    compared: type = pretend.compared(fractions.Fraction)
    value: types.Any = compared(1, 2)
    try:
        assert _special.describe(value) == 'Fraction(1, 2)'
        assert _special.describe([value]) == '[Fraction(1, 2)]'
        assert type(_special.snapshot(value)) is fractions.Fraction
        assert type(_special.plain_number(value)) is fractions.Fraction
        assert not _special.is_nan(value)
    finally:
        pretend.disarm(compared)


@pytest.mark.parametrize(
    'namespace',
    [
        {'__module__': 'spam', '__slots__': ('_numerator', '_denominator')},
        {'__module__': 'fractions'},
        {'__module__': 'fractions', '__slots__': ('_numerator',)},
        {
            '__module__': 'fractions',
            '_numerator': fractions.Fraction.__dict__['_numerator'],
            '_denominator': fractions.Fraction.__dict__['_denominator'],
        },
    ],
    ids=['other module', 'no slots', 'one slot', 'slots of another class'],
)
def test_fraction_lookalike(namespace: dict[str, object]) -> None:
    """Show a class without the slots of a ``fractions`` class by its type."""
    lookalike: type = type('Fraction', (), dict(namespace))

    assert _special.describe(lookalike()) == '<Fraction object>'


class _RecordingSlot:
    """A descriptor that records every read, to replace a slot with."""

    def __init__(self) -> None:
        """Start without reads."""
        self.reads: list[object] = []

    def __get__(self, instance: object, owner: typing.Any = None) -> int:
        """Record the read and give a number."""
        self.reads.append(instance)
        return 1


def test_fraction_class_keeps_the_slots_it_recognised() -> None:
    """Read a recognised ``Fraction`` through the slots it was checked by.

    The class is recognised once, by the slot descriptors in its namespace.
    A descriptor that replaces one later is never called: the value is read
    through the slot descriptors that were checked, in a label as well as
    in a snapshot (TIME-FINAL-05).
    """
    spec: typing.Any = importlib.util.find_spec('fractions')
    module: typing.Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    value: typing.Any = module.Fraction(1, 3)
    with pytest.raises(TypeError):
        python_utils.format_time(1, value)
    recording: _RecordingSlot = _RecordingSlot()
    module.Fraction._numerator = recording

    with pytest.raises(TypeError, match=r'Fraction\(1, 3\)'):
        python_utils.format_time(1, value)
    copy: object = _special.snapshot(value)

    assert copy == fractions.Fraction(1, 3)
    assert recording.reads == []


def test_snapshot_makes_a_fraction_past_replaced_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Make a ``Fraction`` copy through the slots it was recognised by.

    A descriptor that replaces a slot of ``fractions.Fraction`` itself,
    after the class was recognised, is never run, nor does it refuse the
    copy: the copy is stored through the slot descriptors, and the label
    and the seconds of a public caller read them there (TIME-R20-07).
    """
    value: fractions.Fraction = fractions.Fraction(1, 4)
    assert _special.fraction_class(value) is fractions.Fraction
    recording: _RecordingSlot = _RecordingSlot()
    monkeypatch.setattr(fractions.Fraction, '_numerator', recording)
    try:
        copy: object = _special.snapshot(value)
        label: str = _special.describe(copy)
        sampled: typing.Callable[[], object] = python_utils.decorators.sample(
            typing.cast(typing.Any, value)
        )(lambda: 'spam')
    finally:
        monkeypatch.undo()

    assert label == 'Fraction(1, 4)'
    assert _special.fraction_parts(copy) == (1, 4)
    assert callable(sampled)
    assert recording.reads == []


def test_new_fraction_stores_lowest_terms() -> None:
    """Store a ``Fraction`` as its constructor does (TIME-R20-07)."""
    assert _special.fraction_parts(_special.new_fraction(6, -4)) == (-3, 2)
    assert _special.new_fraction(True, 2) == fractions.Fraction(1, 2)
    # Parts that are no ints go through the constructor.
    assert _special.new_fraction(
        fractions.Fraction(1, 2), 3
    ) == fractions.Fraction(1, 6)
    with pytest.raises(ZeroDivisionError):
        _special.new_fraction(1, 0)


@pytest.mark.parametrize(
    ('value', 'label'),
    [
        (['\x00' * 60, 1], '[...]'),
        (['a', '\x00' * 60], "['a', ...]"),
        (['\x00' * 49, 1], '[...]'),
        (['\x00' * 49], repr(['\x00' * 49])),
        ({'\x00' * 60: 1}, '{...}'),
        ({'\x00' * 45: 1}, repr({'\x00' * 45: 1})),
        ({'a': 1, 'b' * 3: '\x00' * 60}, "{'a': 1, ...}"),
    ],
    ids=[
        'escaped',
        'escaped_after',
        'boundary',
        'boundary_alone',
        'key',
        'key_fits',
        'value',
    ],
)
def test_describe_leaves_out_escaped_text_whole(
    value: object, label: str
) -> None:
    """Leave out an item whose escaped text does not fit (TIME-R20-08).

    The length of text is measured by its characters, and the text of a
    character such as NUL takes four. An item whose written text turns out
    longer than its room is left out whole, as ``...``, and a label that is
    too long for its brackets is written again with less room, so no text
    is cut in its middle.
    """
    text: str = _special.describe(value)

    assert text == label
    assert len(text) <= 200


@pytest.mark.parametrize(
    'value',
    [
        [['a' * 100], 'b' * 80],
        (('a' * 100,), 'b' * 80),
        {('a' * 100,): 'b' * 80},
        {'k': ['a' * 100], 'l': 'b' * 70},
    ],
    ids=['list', 'tuple', 'tuple_key', 'dict_of_list'],
)
def test_describe_charges_a_nested_container_once(value: object) -> None:
    """Write a nested label of up to 200 characters in full (TIME-R10-06).

    Every character counts once against the budget, those of a nested
    container included, so a label that fits is written as its ``repr``.
    """
    assert len(repr(value)) <= 200
    assert _special.describe(value) == repr(value)


def test_describe_omits_what_a_nested_label_has_no_room_for() -> None:
    """Leave out the item that takes a nested label past 200 characters."""
    value: list[object] = [['a' * 100], 'b' * 100]

    assert _special.describe(value) == f"[['{'a' * 100}'], ...]"


def test_describe_leaves_out_a_key_that_has_no_room() -> None:
    """Leave out a dict item whose key alone takes the whole budget."""
    assert _special.describe({'a' * 300: 1}) == '{...}'
    assert _special.describe({'k': 1, 'a' * 300: 1}) == "{'k': 1, ...}"


#: The replacements of ``datetime.date`` and ``datetime.datetime``.
_FrozenDate, _FrozenDatetime = frozen_classes.classes()


def _freeze(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the date classes of ``datetime``, as ``freeze_time`` does."""
    monkeypatch.setattr(datetime, 'datetime', _FrozenDatetime)
    monkeypatch.setattr(datetime, 'date', _FrozenDate)


def test_date_fields_are_read_while_datetime_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read the fields past a replacement in the ``datetime`` module.

    The namespace of a replacement holds no field, so each descriptor
    comes from the class in the MRO that defines it (TIME-R13-FG-02).
    """
    real: datetime.datetime = datetime.datetime(
        2000, 1, 2, 3, 4, 5, 6, tzinfo=datetime.timezone.utc
    )
    frozen: datetime.datetime = _FrozenDatetime(2000, 1, 2, 3, 4, fold=1)
    _freeze(monkeypatch)

    wall_clock: datetime.datetime = _special.stored_wall_clock(real)
    text: str = _special.describe(frozen)
    listed: str = _special.describe([frozen])

    # Where the fields are properties, as on PyPy, a subclass is shown by
    # its type instead.
    label: str = _special.type_label(frozen)
    assert wall_clock == real.replace(tzinfo=None)
    assert text.endswith('(2000, 1, 2, 3, 4, fold=1)') or text == label
    assert listed.endswith('(2000, 1, 2, 3, 4, fold=1)]') or (
        listed == f'[{label}]'
    )


def test_date_labels_are_kept_while_datetime_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Label the classes of ``datetime`` past a replacement in the module.

    A date of the class that defines the fields is written as its ``repr``
    writes it, an instance of the replacement is one of a subclass, and
    the wall clock is a plain ``datetime`` (TIME-R13-FG-03).
    """
    real_datetime: type[datetime.datetime] = datetime.datetime
    real: datetime.datetime = datetime.datetime(2000, 1, 2, 3, 4, 5, 6)
    day: datetime.date = datetime.date(2000, 1, 2)
    frozen: datetime.datetime = _FrozenDatetime(2000, 1, 2, 3, 4, 5)
    _freeze(monkeypatch)

    texts: list[str] = [_special.describe(value) for value in (real, day)]
    frozen_text: str = _special.describe(frozen)
    wall_clock: object = _special.stored_wall_clock(frozen)

    assert texts == [
        'datetime.datetime(2000, 1, 2, 3, 4, 5, 6)',
        'datetime.date(2000, 1, 2)',
    ]
    # Where the fields are properties, as on PyPy, a subclass is shown by
    # its type instead.
    assert frozen_text in (
        'FrozenDatetime(2000, 1, 2, 3, 4, 5)',
        _special.type_label(frozen),
    )
    assert type(wall_clock) is real_datetime


@pytest.mark.parametrize('c_module', [False, True], ids=['module', 'c_module'])
def test_date_labels_verify_a_replacement_before_its_fields(
    monkeypatch: pytest.MonkeyPatch, c_module: bool
) -> None:
    """Show a value by its type when the date classes cannot be verified.

    A replacement of ``datetime.date`` that holds the descriptor of
    ``year`` of the built-in class, inherits ``month`` and has a ``day``
    property of its own counts as the class that defines the fields. Its
    fields are not read while an error message is built, so the property
    does not run, also where it replaced the class in the C module
    ``_datetime`` as well, as ``freezegun.freeze_time`` does (TIME-R25-02).
    """
    reads: list[str] = []

    def read_day(self: object) -> int:
        """Record a read of the field."""
        reads.append('day')
        return 2

    real_date: types.Any = datetime.date
    namespace: dict[str, object] = {
        'year': vars(real_date)['year'],
        'day': property(read_day),
    }
    recording: types.Any = type('Recording', (real_date,), namespace)
    value: types.Any = recording(2000, 1, 2)
    monkeypatch.setattr(datetime, 'date', recording)
    # PyPy has no C module, and there the module itself is patched again.
    patched: object = (
        sys.modules.get('_datetime', datetime) if c_module else datetime
    )
    monkeypatch.setattr(patched, 'date', recording)

    text: str = _special.describe(value)
    listed: str = _special.describe([value, 'a' * 300])
    with pytest.raises(TypeError) as raised:
        python_utils.delta_to_seconds(value)
    # A label that reads no field of the replacement keeps its text.
    with pytest.raises(ValueError) as zero:
        python_utils.format_time(1, datetime.timedelta(0))

    label: str = _special.type_label(value)
    assert str(zero.value) == (
        'precision must be positive, not datetime.timedelta(0)'
    )
    assert reads == []
    assert text == label
    assert listed.startswith(f'[{label}, ')
    assert label in str(raised.value)


def test_date_labels_read_the_datetime_modules_without_hooks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read the date classes from the namespaces of the modules.

    A module ``__getattr__`` runs for a name its namespace lacks. The
    classes of ``_datetime``, or of ``datetime`` where there is no C
    module, as on PyPy, are read from the namespace, so the hook does not
    run while an error message is built (TIME-R26-04). A missing class
    leaves the others verified, so a genuine date and a zero timedelta
    keep their labels (TIME-R27-02).
    """
    calls: list[str] = []
    module: types.Any = sys.modules.get('_datetime', datetime)
    saved: type = module.time

    def module_getattr(name: str) -> object:
        """Record a lookup of a missing name, and answer it."""
        calls.append(name)
        return saved

    day: types.Any = datetime.date(2000, 1, 2)
    monkeypatch.delattr(module, 'time')
    monkeypatch.setattr(module, '__getattr__', module_getattr, raising=False)

    with pytest.raises(TypeError) as raised:
        python_utils.delta_to_seconds(day)
    listed: str = _special.describe([day, 'a' * 300])
    with pytest.raises(ValueError) as zero:
        python_utils.format_time(1, datetime.timedelta(0))

    assert calls == []
    assert str(raised.value).endswith('datetime.date(2000, 1, 2)')
    assert listed.startswith('[datetime.date(2000, 1, 2), ')
    assert str(zero.value) == (
        'precision must be positive, not datetime.timedelta(0)'
    )


def test_stored_wall_clock_needs_the_date_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse to read a wall clock without the classes of ``datetime``.

    The class of the wall clock is read from the namespace of the
    ``datetime`` module, and with no class by that name there is none to
    make it with (TIME-R26-04).
    """
    real: datetime.datetime = datetime.datetime(2000, 1, 2, 3, 4)
    monkeypatch.setattr(datetime, 'datetime', 0)

    with pytest.raises(TypeError, match='no date classes'):
        _special.stored_wall_clock(real)


def test_date_labels_verify_a_pure_class_by_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read properties only of the pure Python date class of the stdlib.

    An unrelated class that took the place of ``datetime.date`` and holds
    ``year``, ``month`` and ``day`` as properties of its own has the shape
    of a pure Python date class, but no stdlib module defines it, so its
    getters do not run while an error message is built (TIME-R27-01).
    """
    reads: list[str] = []

    def reader(name: str) -> object:
        """Return a property that records a read of the field."""

        def read(self: object) -> int:
            """Record the read."""
            reads.append(name)
            return 1

        return property(read)

    namespace: dict[str, object] = {
        name: reader(name) for name in ('year', 'month', 'day')
    }
    unrelated: types.Any = type('Unrelated', (), namespace)
    value: types.Any = unrelated()
    monkeypatch.setattr(datetime, 'date', unrelated)

    text: str = _special.describe(value)
    listed: str = _special.describe([value, 'a' * 300])
    with pytest.raises(TypeError) as raised:
        python_utils.delta_to_seconds(value)

    label: str = _special.type_label(value)
    assert reads == []
    assert text == label
    assert listed.startswith(f'[{label}, ')
    assert label in str(raised.value)
