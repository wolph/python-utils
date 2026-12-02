"""Tests for the error message text of ``python_utils._special``."""

import datetime
import decimal
import fractions
import platform
import sys
import typing

import pytest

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
    """Write a ``Decimal`` subclass from its stored value where that is C."""
    expected: str = (
        '<HookedDecimal object>' if PURE_PYTHON else "Decimal('1.5')"
    )

    assert _special.describe(HookedDecimal('1.5')) == expected


def test_describe_int_too_long_to_write_by_its_size() -> None:
    """Write an int beyond the digit limit by its number of bits."""
    value: int = 10**5000

    assert _special.describe(value) == '<int of 16610 bits>'
    assert _special.describe(HookedInt(value)) == '<int of 16610 bits>'
    assert _special.describe(fractions.Fraction(value, 3)) == (
        'Fraction(<int of 16610 bits>, 3)'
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
    text: str = _special.describe([10**300, 1])
    assert len(text) == 200
    assert text.endswith('...')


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
