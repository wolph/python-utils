"""Tests for the value labels of the error messages (R9-ERROR-01, R1).

A label is written per type, through the builtin class that holds the
state, so no code of the caller runs while an error message is built. The
hooks below record every call and the tests check that none was made.
"""

import datetime
import decimal
import fractions
import gc
import importlib
import importlib.util
import sys
import types
import typing
import weakref

import pytest

from _python_utils_tests import colliding, int_digits
from python_utils import _messages, converters, formatters

#: Every call that a hook of the caller received.
_Calls: typing.TypeAlias = list[str]

#: The decimal module of PyPy is written in Python, so its ``__str__``
#: reads the digits through attribute lookup on the value.
_PURE_DECIMAL: bool = hasattr(decimal.Decimal.__dict__['__str__'], '__code__')

#: The datetime module of PyPy has properties for its fields.
_PURE_DATETIME: bool = type(datetime.date.__dict__['year']).__name__ not in (
    'getset_descriptor',
    'member_descriptor',
)

_UTC5: datetime.timezone = datetime.timezone(datetime.timedelta(hours=5))
_NAMED: datetime.timezone = datetime.timezone(
    datetime.timedelta(hours=-5, minutes=-30), 'X'
)

#: Values whose label is their builtin ``repr``, on every interpreter.
_LIKE_REPR: list[object] = [
    None,
    True,
    False,
    0,
    -5,
    2**70,
    1.5,
    float('nan'),
    -0.0,
    float('-inf'),
    1 + 2j,
    'a\'b"',
    b'\x00a',
    bytearray(b'ab'),
    decimal.Decimal('-5.0'),
    decimal.Decimal('NaN'),
    decimal.Decimal('sNaN'),
    decimal.Decimal('-Infinity'),
    decimal.Decimal('1E+5'),
    fractions.Fraction(1, 2),
    fractions.Fraction(-3),
    datetime.date(2024, 1, 2),
    datetime.datetime(2024, 1, 2),
    datetime.datetime(2024, 1, 2, 3, 4, 0, 7),
    datetime.datetime(
        2024, 1, 2, 3, 4, 5, 6, tzinfo=datetime.timezone.utc, fold=1
    ),
    datetime.datetime(2024, 1, 2, 3, 4, 5, tzinfo=_UTC5),
    datetime.datetime.min,
    datetime.datetime.max,
    datetime.time(0, 0),
    datetime.time(1, 2, 3, fold=1),
    datetime.time(1, 2, 0, 5, tzinfo=_NAMED),
    datetime.time(
        23, 59, 59, tzinfo=datetime.timezone(datetime.timedelta(0), 'UTC')
    ),
    datetime.timedelta(0),
    datetime.timedelta(-1, 5, 7),
    datetime.timedelta(seconds=3),
    datetime.timedelta(microseconds=1),
    [1, 'a', (2,)],
    [],
    (),
    (1,),
    (1, 2),
    {},
    {'a': [1, 2], 3: None},
]


@pytest.mark.parametrize('value', _LIKE_REPR, ids=repr)
def test_label_of_a_builtin_value_is_its_repr(value: object) -> None:
    """Write builtin values exactly as their ``repr`` does."""
    assert _messages.shown(value) == repr(value)


def _hooks(base: type, calls: _Calls) -> dict[str, object]:
    """Return hooks that record every call, for a class made from ``base``.

    ``__getattribute__`` records and then reads the attribute, the others
    record and raise.
    """

    def getattribute(self: object, name: str) -> object:
        calls.append(f'__getattribute__ {name}')
        return object.__getattribute__(self, name)

    def refuse(hook: str) -> typing.Callable[..., typing.NoReturn]:
        def refused(*arguments: object) -> typing.NoReturn:
            calls.append(hook)
            raise RuntimeError(f'no {hook}')

        return refused

    hooks: dict[str, object] = {'__getattribute__': getattribute}
    for hook in ('__repr__', '__str__', '__eq__', '__hash__', '__format__'):
        hooks[hook] = refuse(hook)

    return hooks


def _recording(base: type, calls: _Calls) -> type:
    """Return a subclass of ``base`` whose hooks record every call."""
    return type(
        f'Recording{base.__name__.title()}', (base,), _hooks(base, calls)
    )


@pytest.mark.parametrize(
    ('base', 'argument', 'label'),
    [
        (int, 5, '5'),
        (float, 2.5, '2.5'),
        (complex, 1j, '1j'),
        (str, 'abc', "'abc'"),
        (bytes, b'ab', "b'ab'"),
        (bytearray, b'ab', "RecordingBytearray(b'ab')"),
        (list, [1, 2], '[1, 2]'),
        (tuple, (1,), '(1,)'),
        (dict, {1: 2}, '{1: 2}'),
    ],
    ids=lambda value: getattr(value, '__name__', None),
)
def test_label_never_calls_a_hook_of_a_builtin_subclass(
    base: type, argument: object, label: str
) -> None:
    """Read builtin subclasses with the methods of the builtin class."""
    calls: _Calls = []
    value: object = _recording(base, calls)(argument)
    calls.clear()
    assert _messages.shown(value) == label
    assert calls == []


def test_label_never_calls_a_hook_of_a_container_subclass() -> None:
    """Read the items with the methods of ``list`` and ``dict`` (R1)."""
    calls: _Calls = []

    class Listing(list[int]):
        def __len__(self) -> int:
            calls.append('__len__')
            return 0

        def __iter__(self) -> typing.Iterator[int]:
            calls.append('__iter__')
            return iter(())

        def __getitem__(self, index: typing.Any) -> typing.Any:
            calls.append('__getitem__')
            raise RuntimeError('no item')

    class Mapping(dict[int, int]):
        def __len__(self) -> int:
            calls.append('__len__')
            return 0

        def __iter__(self) -> typing.Iterator[int]:
            calls.append('__iter__')
            return iter(())

        def items(self) -> typing.Any:
            calls.append('items')
            return ()

    assert _messages.shown(Listing([1, 2])) == '[1, 2]'
    assert _messages.shown(Mapping({1: 2})) == '{1: 2}'
    assert calls == []


def test_label_never_asks_a_value_for_its_class() -> None:
    """Find the type with ``type()``, not ``isinstance`` (R1).

    ``isinstance`` reads ``__class__`` through the attribute lookup of the
    value when its type is not the class asked for.
    """
    calls: _Calls = []

    def disguise(self: object) -> type:
        calls.append('__class__')
        return int

    # A property named ``__class__`` in the class body.
    disguised: type = type('Disguised', (), {'__class__': property(disguise)})
    assert _messages.shown(disguised()) == '<Disguised object>'
    assert calls == []


def test_label_of_a_decimal_subclass() -> None:
    """Write a Decimal subclass with ``Decimal.__str__`` where it is C (R1).

    The pure Python ``Decimal.__str__`` of PyPy reads the digits through
    attribute lookup on the value, so there a subclass is labelled by its
    type.
    """
    calls: _Calls = []
    value: object = _recording(decimal.Decimal, calls)('1.5')
    calls.clear()
    expected: str = (
        '<RecordingDecimal object>' if _PURE_DECIMAL else "Decimal('1.5')"
    )
    assert _messages.shown(value) == expected
    assert _messages.shown_number(value) == (
        expected if _PURE_DECIMAL else '1.5'
    )
    assert calls == []


class _RaisingFraction(fractions.Fraction):
    """A Fraction whose attribute lookup raises for every name."""

    def __getattribute__(self, name: str) -> typing.NoReturn:
        raise RuntimeError(f'no attribute {name}')


def test_label_of_a_fraction_subclass_whose_lookup_raises() -> None:
    """Read a Fraction through the slots of ``Fraction`` itself (R1)."""
    value: _RaisingFraction = _RaisingFraction(-3, 6)
    assert _messages.shown(value) == '_RaisingFraction(-1, 2)'
    assert _messages.shown_number(value) == '-1/2'
    assert _messages.shown_number(_RaisingFraction(4)) == '4'


def test_label_of_a_fraction_with_a_part_that_is_no_int() -> None:
    """Label a Fraction whose slot holds no int by its type (R1)."""
    value: fractions.Fraction = fractions.Fraction(1, 2)
    slot: typing.Any = fractions.Fraction.__dict__['_numerator']
    slot.__set__(value, 'spam')
    assert _messages.shown(value) == '<Fraction object>'
    assert _messages.shown_number(value) == '<Fraction object>'


def test_label_of_a_fraction_beyond_the_int_digit_limit() -> None:
    """Label a Fraction that CPython cannot write as 4.2.2 did (R1)."""
    value: fractions.Fraction = fractions.Fraction(10**5000, 3)
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        expected: str = (
            '<Fraction with too many digits to show>'
            if limited
            else f'Fraction({10**5000}, 3)'
        )
        assert _messages.shown(value) == expected
        expected_number: str = (
            '<Fraction with too many digits to show>'
            if limited
            else f'{10**5000}/3'
        )
        assert _messages.shown_number(value) == expected_number


@pytest.mark.parametrize(
    ('base', 'arguments', 'written'),
    [
        (datetime.date, (2024, 1, 2), '(2024, 1, 2)'),
        (datetime.datetime, (2024, 1, 2, 3, 4), '(2024, 1, 2, 3, 4)'),
        (datetime.time, (3, 4, 5), '(3, 4, 5)'),
        (datetime.timedelta, (1, 2), '(days=1, seconds=2)'),
    ],
    ids=['date', 'datetime', 'time', 'timedelta'],
)
def test_label_of_a_datetime_subclass_never_calls_its_hooks(
    base: type, arguments: tuple[int, ...], written: str
) -> None:
    """Read the fields of a datetime subclass without its hooks (R1).

    The C module of CPython has descriptors that read the stored fields, so
    the subclass is written like its builtin ``repr``. The properties of
    the pure Python module of PyPy read attributes of the value, so there
    the subclass is labelled by its type.
    """
    calls: _Calls = []
    kind: type = _recording(base, calls)
    value: object = kind(*arguments)
    calls.clear()
    name: str = kind.__name__
    expected: str = (
        f'<{name} object>' if _PURE_DATETIME else f'{name}{written}'
    )
    assert _messages.shown(value) == expected
    assert calls == []


class _RaisingZone(datetime.tzinfo):
    """A ``tzinfo`` whose every method raises."""

    def __repr__(self) -> str:
        raise RuntimeError('no repr')

    def utcoffset(self, moment: datetime.datetime | None) -> typing.NoReturn:
        raise RuntimeError('no offset')

    def tzname(self, moment: datetime.datetime | None) -> typing.NoReturn:
        raise RuntimeError('no name')

    def dst(self, moment: datetime.datetime | None) -> typing.NoReturn:
        raise RuntimeError('no dst')


def test_label_of_a_datetime_with_a_tzinfo_that_raises() -> None:
    """Label a ``tzinfo`` by its type, without asking it anything (R1)."""
    value: datetime.datetime = datetime.datetime(
        2024, 1, 2, 3, 4, tzinfo=_RaisingZone()
    )
    assert _messages.shown(value) == (
        'datetime.datetime(2024, 1, 2, 3, 4, tzinfo=<_RaisingZone object>)'
    )
    assert _messages.shown(datetime.time(5, 6, tzinfo=_RaisingZone())) == (
        'datetime.time(5, 6, tzinfo=<_RaisingZone object>)'
    )


def test_label_of_a_timezone_with_a_subclass_name_and_offset() -> None:
    """Write a timezone without the hooks of its name and offset (R1).

    The name is written with ``str.__repr__`` and an offset that is a
    subclass of ``timedelta`` is labelled by its type.
    """
    calls: _Calls = []
    offset: datetime.timedelta = _recording(datetime.timedelta, calls)(hours=2)
    name: str = _recording(str, calls)('zone')
    zone: datetime.timezone = datetime.timezone(offset, name)
    value: datetime.time = datetime.time(1, 2, tzinfo=zone)
    calls.clear()
    assert _messages.shown(value) == (
        'datetime.time(1, 2, tzinfo=datetime.timezone('
        "<RecordingTimedelta object>, 'zone'))"
    )
    assert calls == []


class _RaisingNames(type):
    """A metaclass whose names, order and ``==`` cannot be read.

    A ``__qualname__`` property cannot be written in a class body, because
    the body sets the qualified name of the metaclass itself, so the lookup
    of the metaclass refuses the names instead.
    """

    def __getattribute__(cls, name: str) -> object:
        if name in ('__qualname__', '__name__', '__mro__'):
            raise RuntimeError(f'no {name}')
        return super().__getattribute__(name)

    def __eq__(cls, other: object) -> bool:
        raise RuntimeError('no eq')

    def __hash__(cls) -> int:
        return id(cls)


def _named() -> object:
    """Return an object of a class whose metaclass refuses its names.

    The class is made here, because pytest reads the names of the classes
    of a test module while it collects the tests.
    """

    class _Named(metaclass=_RaisingNames):
        """A class whose metaclass refuses to give its names."""

    return _Named()


def test_label_reads_names_without_the_metaclass() -> None:
    """Read the names of a class with the descriptors of ``type`` (R1)."""
    assert _messages.shown(_named()) == '<_named.<locals>._Named object>'
    assert _messages.type_name(_named()) == '_Named'
    with pytest.raises(TypeError) as exc_info:
        formatters.camel_to_underscore(typing.cast(str, _named()))

    assert str(exc_info.value) == 'expected str, got _Named'


def test_label_when_the_qualified_name_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to ``<object>`` when even the type has no name (R1)."""

    class Refusing:
        def __get__(self, instance: object, owner: object = None) -> str:
            raise RuntimeError('no qualname')

    monkeypatch.setattr(_messages, '_QUALNAME', Refusing())
    assert _messages.shown(object()) == '<object>'


def test_label_without_the_modules_of_the_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip the recipes of modules that are not loaded (R1).

    A value of a class cannot exist before the module of the class is
    loaded, so the label never imports one.
    """
    for module in ('decimal', 'fractions', 'datetime'):
        monkeypatch.delitem(sys.modules, module)

    assert _messages.shown(object()) == '<object object>'
    assert _messages.shown_number(2.5) == '2.5'


def test_label_of_a_cycle_and_of_shared_containers() -> None:
    """Open a container once, also in a cycle (R1)."""
    cyclic: list[object] = [1]
    cyclic.append(cyclic)
    assert _messages.shown(cyclic) == '[1, [...]]'

    mapping: dict[str, object] = {}
    mapping['self'] = mapping
    assert _messages.shown(mapping) == "{'self': {...}}"

    # Every level refers twice to the level below it, so a walk of every
    # reference doubles with each level. Sixteen levels keep the ``repr``
    # of 4.2.2 within a second, so the test fails by assertion there.
    chain: list[object] = []
    for _ in range(16):
        chain = [chain, chain]

    assert _messages.shown(chain) == '[[[...], [...]], [...]]'


def test_label_of_a_container_has_a_budget() -> None:
    """Label at most 2 levels, 8 items and 200 characters (R1)."""
    assert _messages.shown([[[1]]]) == '[[[...]]]'
    assert _messages.shown(tuple(range(9))) == '(0, 1, 2, 3, 4, 5, 6, 7, ...)'
    assert _messages.shown(dict.fromkeys(range(9), 0)) == (
        '{0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0, ...}'
    )
    assert _messages.shown(('x' * 300,)) == '(...)'
    assert _messages.shown(['spam']) == "['spam']"

    item: object
    for item in ('x' * 300, b'x' * 300, bytearray(300), 10**300):
        assert _messages.shown([1, item]) == '[1, ...]'

    long: decimal.Decimal = decimal.Decimal('1' * 300)
    assert _messages.shown([long]) == '[...]'
    assert _messages.shown({'x' * 300: 1}) == '{...}'
    assert _messages.shown({1: 'x' * 300}) == '{...}'
    assert _messages.shown(['x' * 192, [1]]) == '[...]'


@pytest.mark.parametrize('size', range(0, 260, 7))
def test_label_of_a_container_never_exceeds_the_budget(size: int) -> None:
    """Keep every container label within 200 characters (R1)."""
    text: str = 'y' * size
    for value in (
        [text] * 9,
        [[text, text], (text,), {text: text}],
        {text: [text, text], 'k': (text,)},
        ([1, text], [2, [3, text]]),
    ):
        assert len(_messages.shown(value)) <= 200


def test_messages_of_the_public_functions_run_no_hooks() -> None:
    """Build the errors of the converters without code of the caller (R1)."""
    calls: _Calls = []
    hooked_text: object = _recording(str, calls)('abc')
    # Text that can be a key, for the name that every key converts to.
    loud_text: object = type(
        'LoudText',
        (str,),
        {
            hook: _hooks(str, calls)[hook]
            for hook in ('__repr__', '__str__', '__format__')
        },
    )('abc')
    hooked_list: object = _recording(list, calls)([hooked_text])
    calls.clear()

    scale: typing.Any = converters.scale_1024
    with pytest.raises(TypeError) as exc_info:
        scale(hooked_list, 3)

    assert str(exc_info.value) == "x must be a number, got ['abc']"

    with pytest.raises(TypeError) as exc_info:
        scale(1, hooked_text)

    assert str(exc_info.value) == "n_prefixes must be an integer, got 'abc'"

    to_int: typing.Any = converters.to_int
    with pytest.raises(TypeError) as exc_info:
        to_int('abc', regexp=_named())

    assert str(exc_info.value) == (
        'unknown argument for regexp parameter: '
        '<_named.<locals>._Named object>'
    )

    def same(key: object) -> object:
        return loud_text

    apply: typing.Any = formatters.apply_recursive
    with pytest.raises(ValueError) as collision:
        apply(same, {_named(): 1, 'b': 2})

    assert str(collision.value) == (
        "keys <_named.<locals>._Named object> and 'b' both convert to 'abc'"
    )
    assert calls == []


class _Unwritable(fractions.Fraction):
    """A Fraction whose ``repr``, ``str`` and ``format`` raise."""

    def __repr__(self) -> str:
        raise RuntimeError('no repr')

    def __str__(self) -> str:
        raise RuntimeError('no str')

    def __format__(self, spec: str) -> str:
        raise RuntimeError('no format')


def test_remap_empty_range_of_a_fraction_subclass() -> None:
    """Write the bounds of an empty range without their hooks (R1)."""
    half: _Unwritable = _Unwritable(1, 2)
    remap: typing.Any = converters.remap
    arguments: tuple[object, ...]
    for arguments in (
        (0.5, half, half, 0, 1),
        (decimal.Decimal(1), half, half, 0, 1),
    ):
        with pytest.raises(ValueError) as exc_info:
            remap(*arguments)

        assert str(exc_info.value) == 'Input range (1/2 to 1/2) is empty'


def _pure_datetime() -> types.ModuleType:
    """Return the pure Python ``datetime`` module of this interpreter.

    PyPy has only that one. CPython 3.12 and later ship it as
    ``_pydatetime``, and before that ``datetime.py`` holds it and replaces
    it by the C module at its end, which an import of ``_datetime`` that
    fails prevents.
    """
    if _PURE_DATETIME:
        return datetime

    try:
        return importlib.import_module('_pydatetime')
    except ImportError:
        pass

    spec: typing.Any = importlib.util.spec_from_file_location(
        '_pure_datetime', datetime.__file__
    )
    module: types.ModuleType = importlib.util.module_from_spec(spec)
    blocked: object = sys.modules.get('_datetime')
    sys.modules['_datetime'] = typing.cast(types.ModuleType, None)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules['_datetime'] = typing.cast(types.ModuleType, blocked)

    return module


def test_label_with_the_pure_python_datetime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read only the exact classes of a pure Python ``datetime`` (R1).

    Its fields are properties that read attributes of the value, which a
    subclass can intercept, so a subclass is labelled by its type. The
    pure module writes ``tzinfo`` before ``fold``.
    """
    pure: typing.Any = _pure_datetime()
    monkeypatch.setitem(sys.modules, 'datetime', pure)
    calls: _Calls = []
    kind: type = _recording(pure.date, calls)
    value: object = kind(2024, 1, 2)
    calls.clear()
    assert _messages.shown(value) == f'<{kind.__qualname__} object>'
    assert calls == []

    moment: object = pure.datetime(
        2024, 1, 2, 3, 4, 5, 6, tzinfo=pure.timezone.utc, fold=1
    )
    assert _messages.shown(moment) == (
        'datetime.datetime(2024, 1, 2, 3, 4, 5, 6, '
        'tzinfo=datetime.timezone.utc, fold=1)'
    )
    zone: object = pure.timezone(pure.timedelta(hours=1), 'A')
    assert _messages.shown(pure.time(1, 2, tzinfo=zone, fold=1)) == (
        'datetime.time(1, 2, tzinfo=datetime.timezone('
        "datetime.timedelta(seconds=3600), 'A'), fold=1)"
    )


def test_label_with_the_pure_python_decimal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write only an exact Decimal of the pure Python ``decimal`` (R1).

    Its ``__str__`` reads the digits through attribute lookup on the
    value, which a subclass can intercept.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    calls: _Calls = []
    value: object = _recording(pure.Decimal, calls)('1.5')
    calls.clear()
    assert _messages.shown(value) == '<RecordingDecimal object>'
    assert _messages.shown_number(value) == '<RecordingDecimal object>'
    assert calls == []
    assert _messages.shown(pure.Decimal('-2.5')) == "Decimal('-2.5')"


def _recorded_scalars(
    monkeypatch: pytest.MonkeyPatch,
) -> list[object]:
    """Record every value that ``_messages`` writes as a scalar."""
    written: list[object] = []
    scalar: typing.Any = vars(_messages)['_scalar']

    def recording(
        value: object, mro: tuple[type, ...], room: int = sys.maxsize
    ) -> str:
        written.append(value)
        return typing.cast(str, scalar(value, mro, room))

    monkeypatch.setattr(_messages, '_scalar', recording)
    return written


@pytest.mark.parametrize(
    'value',
    [
        pytest.param(fractions.Fraction(10**300, 3), id='Fraction'),
        pytest.param(decimal.Decimal('1' * 1000), id='Decimal'),
        pytest.param(
            decimal.Decimal('0.' + '1' * 1000), id='Decimal fraction'
        ),
        pytest.param(
            decimal.Decimal('1' * 1000 + 'E+50'), id='Decimal exponent'
        ),
        pytest.param(
            type('B' * 10_000, (bytearray,), {})(b'a'),
            id='bytearray subclass of a long name',
        ),
    ],
)
def test_label_skips_a_long_item_without_writing_it(
    monkeypatch: pytest.MonkeyPatch, value: object
) -> None:
    """Skip a container item that cannot fit before writing it (R9-ERROR-02).

    A Fraction is measured by the bits of its parts and a Decimal by the
    memory of its digits, so an item that is cut costs no work in
    proportion to its size.
    """
    written: list[object] = _recorded_scalars(monkeypatch)
    assert _messages.shown([value]) == '[...]'
    assert _messages.shown({'spam': value}) == '{...}'
    assert all(item is not value for item in written)


def test_label_skips_a_dict_value_after_a_long_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check the room left after a key before the value (R9-ERROR-02).

    The key takes all but one character of the room, so the value is
    measured against that one character and never written.
    """
    written: list[object] = _recorded_scalars(monkeypatch)
    value: decimal.Decimal = decimal.Decimal('1' * 1000)
    key: str = 'k' * 193
    assert _messages.shown({key: value}) == '{...}'
    assert key in written
    assert all(item is not value for item in written)


def test_label_keeps_short_numbers_in_a_container() -> None:
    """Write numbers that fit as before (R9-ERROR-02)."""
    assert _messages.shown(
        [fractions.Fraction(1, 3), decimal.Decimal('1' * 60), 10**50]
    ) == ("[Fraction(1, 3), Decimal('" + '1' * 60 + "'), " + str(10**50) + ']')


#: Decimal texts and the labels written from the fields of a pure Python
#: Decimal made from them.
_PURE_DECIMAL_LABELS: list[tuple[str, str]] = [
    ('-2.5', "Decimal('-2.5')"),
    ('0', "Decimal('0')"),
    ('-0E-3', "Decimal('-0.000')"),
    ('0.000001', "Decimal('0.000001')"),
    ('1E-7', "Decimal('1E-7')"),
    ('123E+2', "Decimal('1.23E+4')"),
    ('12345678901234567890', "Decimal('12345678901234567890')"),
    ('1E+999999', "Decimal('1E+999999')"),
    ('1E-999999', "Decimal('1E-999999')"),
    ('1E+1000000', '<Decimal object>'),
    ('-1E-1000000', '<Decimal object>'),
    ('-Infinity', "Decimal('-Infinity')"),
    ('NaN', "Decimal('NaN')"),
    ('-sNaN12', "Decimal('-sNaN12')"),
]


def _refuse(*arguments: object) -> typing.NoReturn:
    """Stand in for a method or function that a label must not call."""
    raise AssertionError('called')


@pytest.mark.parametrize(
    ('text', 'expected'),
    _PURE_DECIMAL_LABELS,
    ids=[text for text, _ in _PURE_DECIMAL_LABELS],
)
def test_label_of_a_pure_decimal_from_its_fields(
    monkeypatch: pytest.MonkeyPatch, text: str, expected: str
) -> None:
    """Write a pure Python Decimal from its four fields (HOST-R13-CLASSES A).

    Its ``__str__`` reads the current context with ``getcontext()`` for the
    exponent letter, so the label is formatted from ``_sign``, ``_int``,
    ``_exp`` and ``_is_special``, and an exponent of more than six digits
    gets the label of the type.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    value: object = pure.Decimal(text)
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    name: str
    for name in ('__str__', '__repr__', '__format__'):
        monkeypatch.setattr(pure.Decimal, name, _refuse)
    monkeypatch.setattr(pure, 'getcontext', _refuse)
    monkeypatch.setattr(pure, 'Context', _refuse)
    assert _messages.shown(value) == expected
    number: str = (
        expected[len("Decimal('") : -len("')")]
        if expected.startswith('Decimal')
        else expected
    )
    assert _messages.shown_number(value) == number


@pytest.mark.parametrize(
    ('slot', 'part'),
    [
        pytest.param('_int', 'abc', id='letters'),
        pytest.param('_int', '\u0663', id='digit that is no ASCII'),
        pytest.param('_int', '', id='no digits'),
        pytest.param('_sign', 2, id='sign'),
        pytest.param('_exp', 'X', id='exponent text of a number'),
        pytest.param('_is_special', True, id='special flag of a number'),
    ],
)
def test_label_of_a_pure_decimal_with_fields_out_of_range(
    monkeypatch: pytest.MonkeyPatch, slot: str, part: object
) -> None:
    """Label a pure Decimal whose fields are of the right type but unusable.

    The slots can be written, and a sign other than 0 or 1, digits that are
    no ASCII digits or an exponent text of a finite number cannot be
    formatted (HOST-R13-CLASSES A).
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    value: object = pure.Decimal('1.5')
    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(pure.Decimal)
    )
    slots[slot].__set__(value, part)
    assert _messages.shown(value) == '<Decimal object>'
    assert _messages.shown_number(value) == '<Decimal object>'


def test_label_of_a_pure_decimal_beyond_the_int_digit_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep a pure Decimal label within the digit limit of ``int``.

    A coefficient of more digits than ``sys.get_int_max_str_digits()``
    gets the label of the type, as the ints in a label do
    (HOST-R13-CLASSES A).
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    value: object = pure.Decimal((0, (1,) * 5000, 0))
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        expected: str = (
            '<Decimal object>' if limited else f"Decimal('{'1' * 5000}')"
        )
        assert _messages.shown(value) == expected


def test_label_skips_a_long_pure_python_decimal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measure an exact Decimal of the pure Python ``decimal`` by its digits.

    A subclass is labelled by its type, which is short, so it is written.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    written: list[object] = _recorded_scalars(monkeypatch)
    value: object = pure.Decimal('1' * 1000)
    assert _messages.shown([value]) == '[...]'
    assert all(item is not value for item in written)
    assert _messages.shown([pure.Decimal('2.5')]) == "[Decimal('2.5')]"
    subclass: typing.Any = type('PureDecimal', (pure.Decimal,), {})
    assert _messages.shown([subclass('1' * 1000)]) == '[<PureDecimal object>]'


def test_label_of_an_item_that_cannot_be_measured() -> None:
    """Write an item whose parts are no ints, labelled by its type."""
    value: fractions.Fraction = fractions.Fraction(1, 2)
    slot: typing.Any = fractions.Fraction.__dict__['_numerator']
    slot.__set__(value, 'spam')
    assert _messages.shown([value]) == '[<Fraction object>]'


#: A name far longer than the budget of a label.
_LONG_NAME: str = 'x' * 10_000


def _rendered_lengths(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the length of every class or zone label that is written."""
    lengths: list[int] = []
    name: str
    for name in ('type_label', 'type_name', '_tzinfo'):
        writer: typing.Any = vars(_messages)[name]

        def recording(*arguments: object, writer: typing.Any = writer) -> str:
            text: str = writer(*arguments)
            lengths.append(len(text))
            return text

        monkeypatch.setattr(_messages, name, recording)
    return lengths


class _LongZoneClass(datetime.tzinfo):
    """A tzinfo whose class gets a long qualified name below."""

    def utcoffset(self, dt: datetime.datetime | None) -> datetime.timedelta:
        return datetime.timedelta(0)

    def dst(self, dt: datetime.datetime | None) -> datetime.timedelta:
        return datetime.timedelta(0)

    def tzname(self, dt: datetime.datetime | None) -> str:
        return 'spam'


_LongZoneClass.__qualname__ = _LONG_NAME
_LONG_ZONE: datetime.timezone = datetime.timezone(
    datetime.timedelta(hours=1), _LONG_NAME
)


@pytest.mark.parametrize(
    'value',
    [
        pytest.param(
            datetime.datetime(2000, 1, 2, tzinfo=_LONG_ZONE),
            id='datetime with a long zone name',
        ),
        pytest.param(
            datetime.time(1, 2, tzinfo=_LONG_ZONE),
            id='time with a long zone name',
        ),
        pytest.param(
            datetime.datetime(2000, 1, 2, tzinfo=_LongZoneClass()),
            id='tzinfo of a long class name',
        ),
        pytest.param(
            type('Spam', (), {'__qualname__': _LONG_NAME})(),
            id='object of a long class name',
        ),
        pytest.param(
            type(_LONG_NAME, (datetime.date,), {})(2000, 1, 2),
            id='date subclass of a long name',
        ),
        pytest.param(
            type(_LONG_NAME, (datetime.time,), {})(1, 2),
            id='time subclass of a long name',
        ),
        pytest.param(
            type(_LONG_NAME, (fractions.Fraction,), {})(1, 3),
            id='Fraction subclass of a long name',
        ),
    ],
)
def test_label_skips_a_long_fragment_without_writing_it(
    monkeypatch: pytest.MonkeyPatch, value: object
) -> None:
    """Measure every fragment of an item before writing it (R9-ERROR-05).

    A zone name and a class name are parts of a label that can be of any
    length. Inside a container each one is measured against the room that
    is left before it is written, so an item that is cut costs no work in
    proportion to its size.
    """
    lengths: list[int] = _rendered_lengths(monkeypatch)
    assert _messages.shown([value]) == '[...]'
    assert _messages.shown({'spam': value}) == '{...}'
    assert all(length <= 200 for length in lengths)


#: The hooks of ``_Fold`` that were called, in order.
_FOLD_HOOKS: list[str] = []


class _Fold(int):
    """A fold whose own methods record that they were called."""

    def __bool__(self) -> bool:
        _FOLD_HOOKS.append('__bool__')
        return False

    def __repr__(self) -> str:
        _FOLD_HOOKS.append('__repr__')
        return '0'


def _datetime_with_fold(fold: int) -> datetime.datetime:
    return datetime.datetime(2000, 1, 2, fold=fold)


def _time_with_fold(fold: int) -> datetime.time:
    return datetime.time(1, 2, fold=fold)


@pytest.mark.parametrize(
    ('make', 'label'),
    [
        pytest.param(
            _datetime_with_fold,
            'datetime.datetime(2000, 1, 2, 0, 0, fold=1)',
            id='datetime',
        ),
        pytest.param(
            _time_with_fold, 'datetime.time(1, 2, fold=1)', id='time'
        ),
    ],
)
def test_label_writes_a_fold_without_testing_it(
    make: typing.Callable[[int], object], label: str
) -> None:
    """Write the fold with ``int.__repr__``, never by its truth.

    The pure Python ``datetime`` of PyPy keeps an int subclass given as the
    fold, with its own ``__bool__`` and ``__repr__``. The C ``datetime``
    stores a plain int.
    """
    value: object = make(_Fold(1))
    _FOLD_HOOKS.clear()
    assert _messages.shown(value) == label
    assert _messages.shown([value]) == f'[{label}]'
    assert _FOLD_HOOKS == []


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_label_of_an_int_beyond_the_string_limit(limit: int) -> None:
    """Label an int that the int string limit cannot write by its size.

    This was a doctest of ``shown``, which depended on the limit of the
    interpreter that ran it (review CVF-R10-06).
    """
    value: int = 10**5000
    with int_digits.int_digit_limit(limit) as limited:
        expected: str = (
            f'<int of {value.bit_length()} bits>'
            if limited
            else int.__repr__(value)
        )
        assert _messages.shown(value) == expected


@pytest.mark.parametrize(
    ('slot', 'kind'),
    [
        pytest.param('_int', 'text', id='digits'),
        pytest.param('_exp', 'number', id='exponent'),
        pytest.param('_sign', 'number', id='sign'),
        pytest.param('_int', 'list', id='digits of a list'),
        pytest.param('_int', 'unset', id='no parts stored'),
    ],
)
def test_label_of_a_pure_decimal_with_a_part_of_another_type(
    monkeypatch: pytest.MonkeyPatch, slot: str, kind: str
) -> None:
    """Label an exact Decimal whose stored part is no plain builtin (R1).

    The slots of the pure Python ``decimal`` can be written, and its
    ``__str__`` calls ``len`` and other methods of the parts, which the
    subclass of a part answers (review CVF-R11-03). Such a Decimal gets
    the label of its type, as a subclass does.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    calls: _Calls = []
    parts: dict[str, object] = {
        'text': _recording(str, calls)('1'),
        'number': _recording(int, calls)(0),
        'list': ['1'],
    }
    value: object = pure.Decimal('1')
    if kind == 'unset':
        value = object.__new__(pure.Decimal)
    else:
        slots: dict[str, typing.Any] = typing.cast(
            'dict[str, typing.Any]', vars(pure.Decimal)
        )
        slots[slot].__set__(value, parts[kind])
    calls.clear()
    assert _messages.shown(value) == '<Decimal object>'
    assert _messages.shown([value, 'x' * 300]) == '[<Decimal object>, ...]'
    with pytest.raises(TypeError, match=r'<Decimal object>$'):
        converters.to_int('1', regexp=typing.cast(typing.Any, value))
    assert calls == []


@pytest.mark.parametrize(
    'target', ['__module__', '_numerator', '_denominator']
)
def test_label_of_a_fraction_with_a_colliding_key(target: str) -> None:
    """Tell a Fraction without comparing a key of its class (CVF-FINAL-01).

    The test of a Fraction looked ``__module__`` and the two slots up in
    the namespace of every class named ``Fraction``, and a lookup compares
    a stored key of the same hash with the name. A ``str`` subclass key ran
    its ``__eq__`` there. Only a namespace of exact ``str`` keys is asked
    now, so such a class is no Fraction and gets the label of its type.
    PyPy stores the key as an exact ``str``, so there it is a Fraction.
    """
    calls: _Calls = []
    pretender: typing.Any = colliding.make_class(
        'Fraction',
        (),
        {
            '__slots__': ('_numerator', '_denominator'),
            '__module__': 'fractions',
        },
        target,
        calls,
    )
    value: typing.Any = object.__new__(pretender)
    value._numerator = 1
    value._denominator = 2
    # Setting the slots looks them up in the namespace of the class, which
    # compares the key too: no call of this package.
    calls.clear()
    if colliding.has_colliding_key(pretender):
        expected: tuple[str, str] = ('<Fraction object>', '<Fraction object>')
    else:
        expected = ('Fraction(1, 2)', '1/2')
    assert _messages.shown(value) == expected[0]
    assert _messages.shown_number(value) == expected[1]
    assert _messages.shown([value]) == f'[{expected[0]}]'
    assert _messages.fraction_class_of(type(value).__mro__) is (
        None if colliding.has_colliding_key(pretender) else pretender
    )
    assert calls == []


def test_fraction_classes_are_checked_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan the namespace of a Fraction class once (CVF-FINAL-01).

    The check for keys of another type than ``str`` reads every key, which
    costs more than the rest of the test. A class can only get exact
    ``str`` keys after it was made, so the verdict is kept for the class.
    The test starts from an empty cache, so earlier tests decide nothing,
    and each result is bound before the cache is looked at, because the
    call writes the cache (review CVF-R20-06).
    """
    recognised: dict[int, typing.Any] = {}
    monkeypatch.setattr(_messages, '_FRACTION_CLASSES', recognised)
    first: type | None = _messages.fraction_class_of(
        fractions.Fraction.__mro__
    )
    assert first is fractions.Fraction
    assert list(recognised) == [id(fractions.Fraction)]
    assert recognised[id(fractions.Fraction)]() is fractions.Fraction

    plain: type = type('Fraction', (), {'__module__': 'fractions'})
    rejected: type | None = _messages.fraction_class_of(plain.__mro__)
    assert rejected is None
    assert list(recognised) == [id(fractions.Fraction)]

    again: type | None = _messages.fraction_class_of(
        fractions.Fraction.__mro__
    )
    assert again is fractions.Fraction
    assert list(recognised) == [id(fractions.Fraction)]


def _fraction_like() -> type:
    """Return a new class that ``fraction_class_of`` recognises."""
    return type(
        'Fraction',
        (),
        {
            '__module__': 'fractions',
            '__slots__': ('_numerator', '_denominator'),
        },
    )


def test_fraction_classes_are_not_kept_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Let a recognised Fraction class go (CVF-R20-05).

    The cache of recognised classes held every class strongly and never
    let one go, one per load of ``fractions`` and any class made with the
    same name, module and slots. It holds weak references now, an entry
    goes with its class, and the cache is emptied at its limit.
    """
    recognised: dict[int, typing.Any] = {}
    monkeypatch.setattr(_messages, '_FRACTION_CLASSES', recognised)
    monkeypatch.setattr(_messages, '_FRACTION_CLASSES_LIMIT', 2)
    first: type = _fraction_like()
    found: type | None = _messages.fraction_class_of((first, object))
    assert found is first
    reference: weakref.ref[type] = weakref.ref(first)
    key: int = id(first)
    del first, found
    gc.collect()
    assert reference() is None
    assert key not in recognised

    second: type = _fraction_like()
    third: type = _fraction_like()
    fourth: type = _fraction_like()
    for cls in (second, third, fourth):
        found = _messages.fraction_class_of((cls, object))
        assert found is cls
    # The fourth class emptied the full cache, which holds it alone.
    assert list(recognised) == [id(fourth)]
    # A class that was emptied out leaves the entry of another class.
    del second, cls
    gc.collect()
    assert list(recognised) == [id(fourth)]


@pytest.mark.parametrize(
    'digits',
    [
        pytest.param('1' * 5000, id='digits'),
        pytest.param('x' * 5000, id='no digits'),
    ],
)
def test_label_of_a_pure_decimal_beyond_the_digit_limit(
    monkeypatch: pytest.MonkeyPatch, digits: str
) -> None:
    """Tell a long coefficient by its length before reading it (CVF-FINAL-02).

    The digits of a pure Python Decimal were scanned for ASCII digits
    before the int string limit turned them away, so a coefficient of a
    million digits was read in full only to be refused. The length is
    checked first now, so a coefficient beyond the limit is never read:
    in a container it is cut by its length, whatever it holds, and on its
    own it gets the label of its type, as before. The limit is set here,
    so CPython 3.10.6, which has none, runs the same test.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    monkeypatch.setattr(
        sys, 'get_int_max_str_digits', lambda: 4300, raising=False
    )
    value: typing.Any = pure.Decimal(1)
    pure.Decimal._int.__set__(value, digits)
    assert _messages.shown(value) == '<Decimal object>'
    assert _messages.shown([value]) == '[...]'


@pytest.mark.parametrize('limit', ['off', 'absent'])
def test_label_of_a_long_pure_decimal_without_a_digit_limit(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    """Cut a long coefficient by its length in a container (CVF-R20-04).

    Without an int string limit, or with the limit off, the digits of a
    pure Python Decimal in a container were scanned in full before the
    label was found too long for the budget. The length is compared with
    the room that is left first now, so the digits are never read, and on
    its own the value is written as before.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    if limit == 'off':
        monkeypatch.setattr(
            sys, 'get_int_max_str_digits', lambda: 0, raising=False
        )
    else:
        monkeypatch.delattr(sys, 'get_int_max_str_digits', raising=False)
    value: typing.Any = pure.Decimal(1)
    # A valid coefficient of digits, which the real limit lets no
    # constructor write.
    pure.Decimal._int.__set__(value, '1' * 5000)
    read: list[object] = []
    fields: typing.Any = vars(_messages)['_decimal_fields']

    def recorded(*arguments: object) -> object:
        read.append(arguments[0])
        return fields(*arguments)

    monkeypatch.setattr(_messages, '_decimal_fields', recorded)
    assert _messages.shown([value]) == '[...]'
    assert read == []
    assert _messages.shown(pure.Decimal('12.5')) == "Decimal('12.5')"
    assert _messages.shown([pure.Decimal('12.5')]) == "[Decimal('12.5')]"


@pytest.mark.parametrize('limit', ['off', 'on'])
@pytest.mark.parametrize(
    'text',
    ['1' * 250 + 'e1000000', '-' + '1' * 250 + 'e-1000000'],
    ids=['large exponent', 'small exponent'],
)
def test_label_of_a_long_pure_decimal_with_an_exponent_out_of_range(
    monkeypatch: pytest.MonkeyPatch, limit: str, text: str
) -> None:
    """Measure the type label of a long Decimal it gets (CVF-R21-05).

    An exponent of more than six digits gives a pure Python Decimal the
    label of its type, which fits in a container. The length of the
    coefficient cut the value to ``...`` before the exponent was checked.
    """
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setitem(sys.modules, 'decimal', pure)
    monkeypatch.setattr(
        sys,
        'get_int_max_str_digits',
        (lambda: 0) if limit == 'off' else (lambda: 4300),
        raising=False,
    )
    value: typing.Any = pure.Decimal(text)
    alone: str = _messages.shown(value)
    inside: str = _messages.shown([value])
    assert alone == '<Decimal object>'
    assert inside == '[<Decimal object>]'


def _recorded_property(name: str, calls: _Calls) -> object:
    """Return a property that records that it was read, and raises."""

    def read(self: object) -> object:
        calls.append(name)
        raise RuntimeError(f'{name} was read')

    return property(read)


def test_label_with_a_date_class_put_in_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read a date class of the module only through stored fields.

    ``datetime.date`` was taken as the class that holds the fields, so a
    subclass put in its place, with a ``year`` property, had that property
    read: with C descriptors the property decided that the module was pure
    Python, whose fields were then read with ``getattr`` (review
    PR85-R15-LABEL-CLASS-TRUST). Only a C getter or a slot is read now,
    found in the classes of the module class. A slot of the pure Python
    ``date`` still holds the year of such a value, so on PyPy it is
    written, as the module class. A datetime is read through its own class
    as before.
    """
    calls: _Calls = []
    real: type = datetime.date
    placed: typing.Any = type(
        'Placed', (real,), {'year': _recorded_property('year', calls)}
    )
    value: object = placed(2020, 1, 2)
    monkeypatch.setattr(datetime, 'date', placed)
    expected: str = (
        'datetime.date(2020, 1, 2)' if _PURE_DATETIME else '<Placed object>'
    )
    assert _messages.shown(value) == expected
    assert _messages.shown(real(2020, 1, 2)) == '<date object>'
    assert _messages.shown(datetime.datetime(2020, 1, 2)) == (
        'datetime.datetime(2020, 1, 2, 0, 0)'
    )
    assert calls == []


def test_label_with_a_date_class_of_a_colliding_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read no namespace of a date class with a key that compares itself.

    A key of a ``str`` subclass in the namespace of a class put in place
    of ``datetime.date`` would run its ``__eq__`` when a field is looked
    up, so such a class is labelled by its type (review CVF-FINAL-01 and
    PR85-R15-LABEL-CLASS-TRUST). PyPy stores an exact ``str``, so there
    the value is written, as the module class.
    """
    calls: _Calls = []
    placed: typing.Any = colliding.make_class(
        'Placed', (datetime.date,), {}, 'year', calls
    )
    value: object = placed(2020, 1, 2)
    calls.clear()
    monkeypatch.setattr(datetime, 'date', placed)
    expected: str = (
        '<Placed object>'
        if colliding.has_colliding_key(placed)
        else 'datetime.date(2020, 1, 2)'
    )
    assert _messages.shown(value) == expected
    assert calls == []


@pytest.mark.parametrize('aliases', ['datetime', 'datetime and _datetime'])
def test_label_with_a_timezone_class_put_in_the_module(
    monkeypatch: pytest.MonkeyPatch, aliases: str
) -> None:
    """Ask a timezone class of the module nothing but its namespace.

    ``datetime.timezone.utc`` and ``__getinitargs__`` were looked up on
    the class of the module, so a class put in its place ran its own
    method (review PR85-R15-LABEL-CLASS-TRUST). The method is called only
    when it is one of a class written in C, the slots of the pure Python
    ``timezone`` are read otherwise, and anything else labels the value by
    its type.
    """
    calls: _Calls = []

    class Zone(datetime.tzinfo):
        utc: typing.ClassVar[object] = None

        def utcoffset(self, moment: object) -> datetime.timedelta:
            return datetime.timedelta(0)

        def dst(self, moment: object) -> None:
            return None

        def tzname(self, moment: object) -> None:
            return None

        def __getinitargs__(self) -> tuple[object, ...]:
            calls.append('__getinitargs__')
            raise RuntimeError('__getinitargs__ was called')

    moment: object = datetime.datetime(2020, 1, 2, tzinfo=Zone())
    monkeypatch.setattr(datetime, 'timezone', Zone)
    c_module: object = sys.modules.get('_datetime')
    if aliases == 'datetime and _datetime' and c_module is not None:
        monkeypatch.setattr(c_module, 'timezone', Zone)
    assert _messages.shown(moment) == '<datetime object>'
    assert calls == []


@pytest.mark.parametrize('aliases', ['decimal', 'decimal and _decimal'])
@pytest.mark.parametrize('writer', ['python', 'c copy', 'object'])
def test_label_with_a_decimal_class_put_in_the_module(
    monkeypatch: pytest.MonkeyPatch, writer: str, aliases: str
) -> None:
    """Read a Decimal class of the module only through C code or slots.

    A subclass put in place of ``decimal.Decimal`` with a ``__str__`` of
    Python had its ``_sign`` property read as the slot of a pure Python
    Decimal (review PR85-R15-LABEL-CLASS-TRUST). Its ``__str__`` was
    called when it was a slot wrapper, also ``object.__str__``, which calls
    the ``__repr__`` of the value (review CVF-R20-01). Only the ``Decimal``
    of the C module itself is written by its own ``__str__`` now, told by
    the class that method names, so a class that copies a method is
    labelled by its type and no method of it is called, also when it was
    put in place of ``_decimal.Decimal`` as well (review CVF-R21-01). PyPy
    has no C ``decimal``, and the pure Python Decimal writes its slots when
    it is made, so the class there has no properties for them.
    """
    calls: _Calls = []
    real: type = decimal.Decimal

    def written(self: object) -> str:
        calls.append('__str__')
        raise RuntimeError('__str__ was called')

    def size(self: object) -> int:
        calls.append('__sizeof__')
        raise RuntimeError('__sizeof__ was called')

    def represented(self: object) -> str:
        calls.append('__repr__')
        raise RuntimeError('__repr__ was called')

    writers: dict[str, object] = {
        'python': written,
        'c copy': vars(real)['__str__'],
        'object': vars(object)['__str__'],
    }
    namespace: dict[str, object] = {
        '__str__': writers[writer],
        '__repr__': represented,
        '__sizeof__': size,
    }
    if not _PURE_DECIMAL:
        namespace['_sign'] = _recorded_property('_sign', calls)
        namespace['_int'] = _recorded_property('_int', calls)
    placed: typing.Any = type('Placed', (real,), namespace)
    value: object = placed('1.5')
    monkeypatch.setattr(decimal, 'Decimal', placed)
    c_module: object = sys.modules.get('_decimal')
    if aliases == 'decimal and _decimal' and c_module is not None:
        monkeypatch.setattr(c_module, 'Decimal', placed)
    assert _messages.shown(value) == '<Placed object>'
    assert _messages.shown([value]) == '[<Placed object>]'
    assert calls == []


class _RecordingModule(types.ModuleType):
    """A module subclass that records every attribute it is asked for."""

    calls: typing.ClassVar[_Calls] = []

    def __getattribute__(self, name: str) -> typing.Any:
        _RecordingModule.calls.append(name)
        raise RuntimeError(f'{name} was looked up')

    def __getattr__(self, name: str) -> typing.Any:
        _RecordingModule.calls.append(name)
        raise RuntimeError(f'{name} was looked up')


class _RecordingObject:
    """An object that is no module and records every attribute lookup."""

    calls: typing.ClassVar[_Calls] = []

    def __getattribute__(self, name: str) -> typing.Any:
        _RecordingObject.calls.append(name)
        raise RuntimeError(f'{name} was looked up')


@pytest.mark.parametrize('name', ['_decimal', 'decimal'])
@pytest.mark.parametrize(
    'kind', [types.ModuleType, _RecordingModule, _RecordingObject]
)
def test_label_with_an_object_put_in_sys_modules(
    monkeypatch: pytest.MonkeyPatch, name: str, kind: type
) -> None:
    """Read only an exact module of ``sys.modules``, by its namespace.

    The class of a loaded module was read with ``getattr``, which ran the
    ``__getattribute__`` of an object that a program put in
    ``sys.modules`` and the ``__getattr__`` of a module subclass. Only an
    exact module is read now, through its namespace, so a Decimal whose
    module was replaced, also by an empty module, is labelled by its type,
    and so is a C Decimal when ``_decimal`` was replaced, because the C
    class is told by identity with the class of that module (review
    CVF-R22-01). A Decimal of the pure Python module of PyPy is still
    written then.
    """
    value: object = decimal.Decimal('1.5')
    calls: _Calls = vars(kind).get('calls', [])
    calls.clear()
    replacement: object = (
        kind() if kind is _RecordingObject else kind('decimal')
    )
    monkeypatch.setitem(sys.modules, name, replacement)
    expected: str = (
        "Decimal('1.5')"
        if name == '_decimal' and _PURE_DECIMAL
        else '<Decimal object>'
    )
    assert _messages.shown(value) == expected
    assert calls == []


class _RecordingText:
    """An argument whose ``__str__`` records that it was called."""

    calls: typing.ClassVar[_Calls] = []

    def __str__(self) -> str:
        _RecordingText.calls.append('__str__')
        raise RuntimeError('__str__ was called')


def test_label_with_a_c_class_put_in_place_of_decimal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call no C method of a class put in place of ``Decimal`` (CVF-R22-01).

    ``BaseException`` is written in C, and its ``__str__`` is a slot
    wrapper of the class itself, which calls the ``__str__`` of its
    argument. Put in place of ``decimal.Decimal``, it passed as the C
    Decimal. Only the ``Decimal`` of the ``_decimal`` module itself, told
    by identity, has its methods called now, so the value is labelled by
    its type and the argument is not asked.
    """
    _RecordingText.calls.clear()
    value: BaseException = BaseException(_RecordingText())
    monkeypatch.setattr(decimal, 'Decimal', BaseException)
    alone: str = _messages.shown(value)
    inside: str = _messages.shown([value])
    assert (alone, inside) == (
        '<BaseException object>',
        '[<BaseException object>]',
    )
    assert _RecordingText.calls == []


class _Opaque:
    """A value of a class that no label knows."""


@pytest.mark.parametrize(
    'value',
    [
        datetime.datetime(2020, 1, 2, tzinfo=datetime.timezone.utc),
        datetime.timedelta(1),
        _Opaque(),
    ],
    ids=['datetime', 'timedelta', 'opaque'],
)
@pytest.mark.parametrize(
    'kind', [types.ModuleType, _RecordingModule, _RecordingObject, 'copy']
)
def test_label_with_an_object_put_in_sys_modules_for_datetime(
    monkeypatch: pytest.MonkeyPatch, kind: object, value: object
) -> None:
    """Read the ``datetime`` classes only from an exact module (CVF-R21-02).

    The classes of ``datetime`` were read with ``getattr`` on whatever
    ``sys.modules`` held, for a datetime and for any value no other label
    knows, which ran a ``__getattribute__`` of the object or a
    ``__getattr__`` of a module subclass. They are read through the
    namespace of an exact module now, so an exact module that holds them
    writes the value as before and anything else gives a type label.
    """
    written: str = _messages.shown(value)
    replacement: object
    calls: _Calls = []
    if kind == 'copy':
        replacement = types.ModuleType('datetime')
        vars(replacement).update(vars(datetime))
    elif kind is _RecordingObject:
        calls = _RecordingObject.calls
        replacement = _RecordingObject()
    else:
        calls = vars(typing.cast(type, kind)).get('calls', [])
        replacement = typing.cast(type, kind)('datetime')
    calls.clear()
    monkeypatch.setitem(sys.modules, 'datetime', replacement)
    expected: str = (
        written
        if kind == 'copy' or type(value) is _Opaque
        else f'<{type(value).__name__} object>'
    )
    label: str = _messages.shown(value)
    assert label == expected
    assert calls == []


@pytest.mark.parametrize('aliases', ['datetime', 'datetime and _datetime'])
def test_label_with_a_timezone_method_of_object(
    monkeypatch: pytest.MonkeyPatch, aliases: str
) -> None:
    """Call no method that a timezone class took from ``object``.

    ``__getinitargs__`` was called when it was a method of a class written
    in C. ``object.__dir__`` is one, and it reads ``__dict__`` through the
    ``__getattribute__`` of the value (review CVF-R20-01). Only a method
    that the C ``timezone`` defines for itself is called now, told by the
    class the method names, also when the class was put in place of
    ``_datetime.timezone`` as well (review CVF-R21-01).
    """
    calls: _Calls = []

    class Zone(datetime.tzinfo):
        utc: typing.ClassVar[object] = None
        __getinitargs__ = vars(object)['__dir__']

        def utcoffset(self, moment: object) -> datetime.timedelta:
            return datetime.timedelta(0)

        def dst(self, moment: object) -> None:
            return None

        def tzname(self, moment: object) -> None:
            return None

        def __getattribute__(self, name: str) -> typing.Any:
            calls.append(name)
            raise RuntimeError(f'{name} was looked up')

    moment: object = datetime.datetime(2020, 1, 2, tzinfo=Zone())
    monkeypatch.setattr(datetime, 'timezone', Zone)
    c_module: object = sys.modules.get('_datetime')
    if aliases == 'datetime and _datetime' and c_module is not None:
        monkeypatch.setattr(c_module, 'timezone', Zone)
    assert _messages.shown(moment) == '<datetime object>'
    assert calls == []


def test_label_of_a_fraction_named_with_a_str_subclass() -> None:
    """Compare the name and module of a class as plain text (CONT-R15-05).

    A class named ``Fraction`` of the module ``fractions``, with both slots,
    whose name and module are of a ``str`` subclass that refuses to be
    compared, is told from a Fraction with the methods of ``str``, so its
    ``__eq__`` never runs, and the class is labelled by its type. PyPy
    stores the name as an exact ``str``, which changes nothing here.
    """
    calls: _Calls = []

    class Name(str):
        def __eq__(self, other: object) -> bool:
            calls.append('__eq__')
            raise RuntimeError('__eq__ of the name')

        def __ne__(self, other: object) -> bool:
            calls.append('__ne__')
            raise RuntimeError('__ne__ of the name')

        __hash__ = str.__hash__

    class Fraction:
        __slots__ = ('_denominator', '_numerator')

    Fraction.__name__ = Name('Fraction')
    Fraction.__qualname__ = 'Fraction'
    Fraction.__module__ = Name('fractions')
    value: typing.Any = Fraction()
    value._numerator = 1
    value._denominator = 2
    assert _messages.shown(value) == '<Fraction object>'
    assert _messages.shown_number(value) == '<Fraction object>'
    assert _messages.shown([value]) == '[<Fraction object>]'
    with pytest.raises(TypeError, match=r'<Fraction object>$'):
        converters.scale_1024(value, 2)
    assert calls == []


def test_label_with_a_date_field_of_a_type_named_with_a_str_subclass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tell the descriptor of a date field by its type (CONT-R15-05).

    Whether the module reads stored fields was decided by the name of the
    type of the ``year`` entry of ``datetime.date``, tested with ``in`` on
    a tuple of names, which ran ``__eq__`` of a name of a ``str`` subclass.
    The type is compared by identity now, so a class put in the module
    whose ``year`` is of such a type is asked nothing and is labelled by
    its type. PyPy stores the name as an exact ``str``, and its pure
    Python ``date`` holds the year in a slot, so there the value is
    written, as the module class.
    """
    calls: _Calls = []

    class Name(str):
        def __eq__(self, other: object) -> bool:
            calls.append('__eq__')
            raise RuntimeError('__eq__ of the name')

        def __ne__(self, other: object) -> bool:
            calls.append('__ne__')
            raise RuntimeError('__ne__ of the name')

        __hash__ = str.__hash__

    class Field:
        """A field whose type has the name of a C getter."""

    Field.__name__ = Name('getset_descriptor')
    placed: typing.Any = type('Placed', (datetime.date,), {'year': Field()})
    value: object = placed(2020, 1, 2)
    monkeypatch.setattr(datetime, 'date', placed)
    expected: str = (
        'datetime.date(2020, 1, 2)' if _PURE_DATETIME else '<Placed object>'
    )
    assert _messages.shown(value) == expected
    assert calls == []
