"""Tests for the conversion helpers in ``python_utils.converters``."""

import abc
import array
import contextlib
import decimal
import enum
import gc
import importlib
import importlib.util
import math
import numbers
import operator
import os
import re
import subprocess
import sys
import time
import types
import typing
import warnings
from fractions import Fraction

import pytest

from _python_utils_tests import colliding, int_digits
from python_utils import converters, formatters

#: Untyped handles for calls with arguments outside the annotations.
_to_int: typing.Any = converters.to_int
_to_float: typing.Any = converters.to_float
_to_unicode: typing.Any = converters.to_unicode
_to_str: typing.Any = converters.to_str
_scale_1024: typing.Any = converters.scale_1024
_remap: typing.Any = converters.remap


@pytest.mark.parametrize('regexp', [r'\d+', re.compile(r'\d+')])
def test_to_int_regexp_without_group(regexp: re.Pattern[str] | str) -> None:
    """Use the whole match when the pattern has no capture group."""
    assert converters.to_int('abc123', regexp=regexp) == 123


@pytest.mark.parametrize('regexp', [r'\d+\.\d+', re.compile(r'\d+\.\d+')])
def test_to_float_regexp_without_group(
    regexp: re.Pattern[str] | str,
) -> None:
    """Use the whole match when the pattern has no capture group."""
    assert converters.to_float('abc1.5', regexp=regexp) == 1.5


def test_regexp_with_groups_keeps_its_group() -> None:
    """Keep the last group for ``to_int`` and the first for ``to_float``."""
    assert converters.to_int('a1b2', regexp=r'(\d)\D(\d)') == 2
    assert converters.to_float('a1b2', regexp=r'(\d)\D(\d)') == 1.0


@pytest.mark.parametrize('value', [0.0001, 1e-9, 2**-11])
def test_scale_1024_small_number(value: float) -> None:
    """Never scale a number below one up to a negative power."""
    assert converters.scale_1024(value, 9) == (value, 0)


@pytest.mark.parametrize('power', range(1, 9))
def test_scale_1024_integer_prefix_boundaries(power: int) -> None:
    """Choose prefixes from the integer value before rounding it to float."""
    boundary = 1024**power
    for value, expected_power in (
        (boundary - 1, power - 1),
        (boundary, power),
        (boundary + 1, power),
    ):
        assert converters.scale_1024(value, 9) == (
            float(value) / 1024**expected_power,
            expected_power,
        )


@pytest.mark.parametrize('power', range(1, 9))
def test_scale_1024_float_prefix_boundaries(power: int) -> None:
    """Keep the float immediately below a prefix boundary in the lower unit."""
    boundary = float(1024**power)
    for value, expected_power in (
        (math.nextafter(boundary, 0.0), power - 1),
        (boundary, power),
        (math.nextafter(boundary, math.inf), power),
    ):
        assert converters.scale_1024(value, 9) == (
            value / 1024**expected_power,
            expected_power,
        )


def test_scale_1024_prefix_limit() -> None:
    """Keep values in the largest available prefix even at higher powers."""
    assert converters.scale_1024(1024**5, 3) == (1024.0**3, 2)


@pytest.mark.parametrize('n_prefixes', [0, -1])
def test_scale_1024_without_prefixes(n_prefixes: int) -> None:
    """Never return a negative power when there are no prefixes."""
    assert converters.scale_1024(2048, n_prefixes) == (2048.0, 0)


@pytest.mark.parametrize('default', [0.0, -1.25])
def test_to_float_float_default(default: float) -> None:
    """Accept the documented float fallback in typed consumer code."""
    assert converters.to_float('missing', default=default) is default
    assert (
        converters.to_float('missing', default=default, regexp=True) is default
    )
    assert converters.to_float('1.5', default=default) == 1.5


class _LessEqualOnly:
    """A numeric type with ``__le__`` and ``__float__``, no ``__lt__``."""

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __le__(self, other: object) -> bool:
        return self.value <= other  # type: ignore[operator]

    def __float__(self) -> float:
        return float(self.value)


def test_scale_1024_accepts_number_without_lt() -> None:
    """Keep the 4.1.4 float path for a type without ``__lt__``."""
    value: _LessEqualOnly = _LessEqualOnly(2048)
    assert converters.scale_1024(value, 9) == (2.0, 1)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ('sign', 'expected'),
    [(1, (math.inf, 8)), (-1, (-math.inf, 8))],
    ids=['positive', 'negative'],
)
def test_scale_1024_overflow_of_a_number_without_lt(
    sign: int, expected: tuple[float, int]
) -> None:
    """Find the sign of a number beyond the float range with ``<=`` (R9)."""
    scale: typing.Any = converters.scale_1024
    assert scale(_LessEqualOnly(sign * 10**400), 9) == expected
    assert scale(_LessEqualOnly(sign * 10**400), 0) == (expected[0], 0)


class _IndexOnlyOf:
    """A number that only knows ``__index__``, without any comparison."""

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __index__(self) -> int:
        return self.value


class _FloatAndIndexOf(_IndexOnlyOf):
    """A number with ``__float__`` and ``__index__``, without comparisons."""

    def __float__(self) -> float:
        return float(self.__index__())


@pytest.mark.parametrize(
    ('sign', 'expected'),
    [(1, (math.inf, 8)), (-1, (-math.inf, 8))],
    ids=['positive', 'negative'],
)
def test_scale_1024_overflow_of_a_number_with_float_and_index(
    sign: int, expected: tuple[float, int]
) -> None:
    """Find the sign of an overflowing number from its int (CVF-R8-01).

    The number has no ``<=``, and ``float()`` raises ``OverflowError`` for
    it, so the int that ``__index__`` returns tells the sign. 4.2.2 raised
    ``TypeError`` at its first comparison.
    """
    scale: typing.Any = converters.scale_1024
    assert scale(_FloatAndIndexOf(sign * 10**400), 9) == expected
    assert scale(_FloatAndIndexOf(sign * 2048), 3) == (sign * 2.0, 1)


@pytest.mark.parametrize(
    ('sign', 'expected'),
    [(1, (math.inf, 8)), (-1, (-math.inf, 8))],
    ids=['positive', 'negative'],
)
def test_scale_1024_overflow_of_a_number_with_only_index(
    sign: int, expected: tuple[float, int]
) -> None:
    """Find the sign of an index-only number from its int (C9, CVF-R5-02).

    Such a number has no ``<=``, so the int that ``__index__`` returns
    tells the sign when it is beyond the float range.
    """
    scale: typing.Any = converters.scale_1024
    assert scale(_IndexOnlyOf(sign * 10**400), 9) == expected
    assert scale(_IndexOnlyOf(sign * 10**400), 0) == (expected[0], 0)
    assert scale(_IndexOnlyOf(sign * 2048), 3) == (sign * 2.0, 1)


@pytest.mark.parametrize(
    'value,old_min,old_max,new_min,new_max',
    [
        (1e200, 0.0, 1e200, 0.0, 1e200),
        (-1e200, 0.0, 1e200, 0.0, 1e200),
        (2e200, 1e200, 3e200, 4e200, 8e200),
        (2e200, 3e200, 1e200, 8e200, 4e200),
        (1e-200, 0.0, 1e-200, 0.0, 1e-200),
        (-1e-200, 0.0, 1e-200, 0.0, 1e-200),
        (2e-200, 1e-200, 3e-200, 4e-200, 8e-200),
        (2e-200, 3e-200, 1e-200, 8e-200, 4e-200),
        (0.1, 0.0, 5e-324, 0.0, 5e-324),
        (5e-324, 0.0, 5e-324, 0.0, 0.1),
        (1e308, 0.0, 1e308, 0.0, 2.0),
        (2.0, 0.0, 1e308, 0.0, 1e308),
        (5e-324, 0.0, 0.66, 0.0, 0.3),
        (5e-324, 0.0, 1 / 1.4, 0.0, 0.4),
        (5 * math.ulp(0.0), 0.0, 0.3, 0.0, 0.03),
    ],
)
def test_remap_extreme_float_product(
    value: float,
    old_min: float,
    old_max: float,
    new_min: float,
    new_max: float,
) -> None:
    """Keep a representable result when the intermediate product is not."""
    v, lo, hi, out_lo, out_hi = map(
        Fraction, (value, old_min, old_max, new_min, new_max)
    )
    expected = float((v - lo) * (out_hi - out_lo) / (hi - lo) + out_lo)
    result = converters.remap(value, old_min, old_max, new_min, new_max)
    # An absolute tolerance would let zero pass for the tiny expected values.
    assert result == pytest.approx(expected, rel=1e-14, abs=0.0)


def test_remap_preserves_normal_float_rounding() -> None:
    """Keep multiplication before division when the product is usable."""
    assert converters.remap(0.1, 0.0, 3.0, 0.0, 7.0) == 0.23333333333333336
    assert converters.remap(0.0, 0.0, 1.0, 0.0, 1.0) == 0.0


def test_remap_preserves_integer_arithmetic() -> None:
    """Keep floor division and integers larger than a float can hold."""
    assert converters.remap(1, 0, 3, 0, -10) == -4
    large = 10**400
    result = converters.remap(large, 0, large, 0, large)
    assert result == large
    assert type(result) is int


@pytest.mark.parametrize('value', ['1e200', '1e-200'])
def test_remap_preserves_decimal_arithmetic(value: str) -> None:
    """Keep Decimal promotion and precision outside the float fallback."""
    number = decimal.Decimal(value)
    result = converters.remap(number, 0.0, number, 0.0, number)
    assert result == number
    assert isinstance(result, decimal.Decimal)


@pytest.mark.parametrize(
    'value,old_min,old_max,new_min,new_max,expected',
    [
        (math.inf, 0.0, 1.0, 0.0, 1.0, math.inf),
        (math.nan, 0.0, 1.0, 0.0, 1.0, math.nan),
        (1e308, -1e308, 1e308, 0.0, 1.0, 1.0),
        (0.0, -1e308, 1e308, 0.0, 1e308, 5e307),
        (1e308, 0.0, 1e308, -1e308, 1e308, 1e308),
        (1e308, 0.0, 0.5, 0.0, 2.0, math.inf),
    ],
)
def test_remap_preserves_nonfinite_arithmetic(
    value: float,
    old_min: float,
    old_max: float,
    new_min: float,
    new_max: float,
    expected: float,
) -> None:
    """Leave a nonfinite value and a final overflow unchanged.

    Since C3 the rows with finite inputs give the exact result, where a
    difference that left the float range used to end in nan or infinity.
    """
    result = converters.remap(value, old_min, old_max, new_min, new_max)
    if math.isnan(expected):
        assert math.isnan(result)
    else:
        assert result == expected


@pytest.mark.parametrize(
    'input_',
    [bytearray(b'12'), memoryview(b'12'), memoryview(bytearray(b'12'))],
)
def test_to_unicode_and_to_str_bytes_like(
    input_: bytearray | memoryview,
) -> None:
    """Read a ``bytearray`` or ``memoryview`` as its bytes (C13)."""
    text = _to_unicode(input_)
    assert text == '12'
    assert type(text) is str

    data = _to_str(input_)
    assert data == b'12'
    assert type(data) is bytes


def test_to_unicode_bytes_like_uses_encoding_and_errors() -> None:
    """Decode a ``bytearray`` with the given encoding and errors (C13)."""
    assert _to_unicode(bytearray(b'\xe9'), encoding='latin-1') == '\xe9'
    assert _to_unicode(memoryview(b'\xff')) == '\ufffd'
    with pytest.raises(UnicodeDecodeError):
        _to_unicode(bytearray(b'\xff'), errors='strict')


class _Float(float):
    """A float subclass, which takes the checked paths of the converters."""

    def __repr__(self) -> str:
        return f'_Float({float.__repr__(self)})'


class _Int(int):
    """An int subclass, which takes the checked paths of the converters."""

    def __repr__(self) -> str:
        return f'_Int({int.__repr__(self)})'


class _Bytes(bytes):
    """A bytes subclass."""


class _Text(str):
    """A str subclass."""


@pytest.mark.parametrize(
    ('input_', 'text', 'data'),
    [
        (42, '42', b'42'),
        (1.5, '1.5', b'1.5'),
        (True, 'True', b'True'),
        # ``str()`` of an int subclass with its own ``repr`` differs per
        # interpreter, and the converters write whatever it gives.
        (_Int(7), str(_Int(7)), str(_Int(7)).encode()),
        (_Bytes(b'ab'), 'ab', b'ab'),
        (_Text('ab'), 'ab', b'ab'),
    ],
    ids=repr,
)
def test_to_unicode_and_to_str_of_numbers_and_subclasses(
    input_: typing.Any, text: str, data: bytes
) -> None:
    """Convert numbers and subclasses of text as 4.2.2 did.

    Plain numbers take a quick path past the checks for bytes-like input,
    the others take the checks.
    """
    assert _to_unicode(input_) == text
    assert type(_to_unicode(input_)) is str
    assert _to_str(input_) == data
    if isinstance(input_, bytes):
        assert _to_str(input_) is input_


@pytest.mark.parametrize(
    ('input_', 'text', 'data'),
    [
        (decimal.Decimal('1.5'), '1.5', b'1.5'),
        (decimal.Decimal('NaN'), 'NaN', b'NaN'),
        (decimal.Decimal('-0'), '-0', b'-0'),
        (decimal.Decimal('1e400'), '1E+400', b'1E+400'),
        (b'ab', 'ab', b'ab'),
        (bytearray(b'ab'), 'ab', b'ab'),
        (memoryview(b'ab'), 'ab', b'ab'),
        (memoryview(bytearray(b'ab')), 'ab', b'ab'),
    ],
    ids=lambda value: type(value).__name__,
)
def test_to_unicode_and_to_str_fast_paths_match_5_0_0(
    input_: typing.Any, text: str, data: bytes
) -> None:
    """Pin the results of the exact-type paths, taken from 5.0.0."""
    assert _to_unicode(input_) == text
    assert type(_to_unicode(input_)) is str
    assert _to_str(input_) == data
    assert type(_to_str(input_)) is bytes


def test_to_unicode_and_to_str_fast_paths_keep_encoding_and_errors() -> None:
    """Pass the encoding and errors of the call on, as 5.0.0 did."""
    assert _to_unicode(b'\xe9', 'latin-1') == '\xe9'
    with pytest.raises(UnicodeDecodeError):
        _to_unicode(b'\xff', errors='strict')
    with pytest.raises(UnicodeEncodeError):
        _to_str('\xe9', 'ascii', 'strict')
    assert _to_str('\xe9', 'ascii', 'ignore') == b''


class _Number(enum.IntEnum):
    """An ``IntEnum`` for the remap tests."""

    THREE = 3


def _decimal(value: str) -> decimal.Decimal:
    """Return a Decimal made of ``value``."""
    return decimal.Decimal(value)


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        (
            ('5', '0', '10', '0', '100'),
            decimal.Decimal('50'),
        ),
        (
            ('1', '0', '3', '0', '1'),
            decimal.Decimal('0.3333333333333333333333333333'),
        ),
        (
            ('2.5', '0', '10', '-1', '1'),
            decimal.Decimal('-0.5'),
        ),
    ],
)
def test_remap_plain_decimals_match_5_0_0(
    arguments: tuple[str, ...], expected: decimal.Decimal
) -> None:
    """Give the results that 5.0.0 gave for five plain Decimals."""
    result = converters.remap(*map(_decimal, arguments))
    assert result == expected
    assert str(result) == str(expected)
    assert type(result) is decimal.Decimal


@pytest.mark.parametrize(
    ('arguments', 'expected_type', 'expected'),
    [
        ((_Int(5), _Int(0), _Int(10), _Int(0), _Int(100)), int, 50),
        ((_Int(5), 0, 10, 0, 100), int, 50),
        ((True, False, True, 0, 10), int, 10),
        ((True, 0, True, 0, 10), int, 10),
        ((_Number.THREE, 0, _Number.THREE, 0, 10), int, 10),
        ((_Number.THREE, _Number.THREE, 6, 0, 10), int, 0),
        (
            (decimal.Decimal('5'), 0, 10, 0, 100),
            decimal.Decimal,
            decimal.Decimal('50'),
        ),
        (
            (5, decimal.Decimal('0'), decimal.Decimal('10'), 0, 100),
            decimal.Decimal,
            decimal.Decimal('50'),
        ),
        (
            (decimal.Decimal('5'), 0.0, 10, 0, 100),
            decimal.Decimal,
            decimal.Decimal('50'),
        ),
        (
            (decimal.Decimal('5'), _Int(0), _Int(10), _Int(0), _Int(100)),
            decimal.Decimal,
            decimal.Decimal('50'),
        ),
    ],
    ids=repr,
)
def test_remap_mixed_argument_types_match_5_0_0(
    arguments: tuple[typing.Any, ...],
    expected_type: type[object],
    expected: object,
) -> None:
    """Keep the result and its type for subclasses and mixed arguments."""
    result: object = typing.cast(object, converters.remap(*arguments))
    assert result == expected
    assert type(result) is expected_type


def test_remap_decimal_context_is_left_alone() -> None:
    """Round in the context of the caller and leave its flags untouched."""
    context = decimal.Context(prec=4, traps=[])
    context.clear_flags()
    with decimal.localcontext(context):
        third = converters.remap(
            _decimal('1'), _decimal('0'), _decimal('3'), 0, 1
        )
        long = converters.remap(
            _decimal('1.23456789'), _decimal('0'), _decimal('3'), 0, 1
        )
        mixed = converters.remap(1, _decimal('0'), _decimal('3'), 0, 1)
        with pytest.raises(ValueError, match='empty'):
            converters.remap(
                _decimal('5'), _decimal('1'), _decimal('1'), 0, 10
            )
    assert str(third) == '0.3333'
    assert str(long) == '0.4117'
    assert str(mixed) == '0.3333'
    assert not any(context.flags.values())
    assert context.prec == 4


def test_remap_decimal_honours_the_trap_of_the_caller() -> None:
    """Raise ``Inexact`` when the caller's context traps it."""
    context = decimal.Context(prec=4, traps=[decimal.Inexact])
    with decimal.localcontext(context), pytest.raises(decimal.Inexact):
        converters.remap(_decimal('1'), _decimal('0'), _decimal('3'), 0, 1)


def test_to_str_keeps_bytes_object() -> None:
    """Return a ``bytes`` input itself, as 4.2.2 did."""
    data: bytes = b'ab'
    assert converters.to_str(data) is data


@pytest.mark.parametrize(
    'input_', [math.inf, -math.inf, decimal.Decimal('Infinity')]
)
def test_to_int_overflow_gives_default(input_: object) -> None:
    """Return the default when ``int()`` raises ``OverflowError`` (C11)."""
    assert _to_int(input_, default=-1) == -1


@pytest.mark.parametrize('input_', [10**400, Fraction(10**400)])
def test_to_float_overflow_gives_default(input_: object) -> None:
    """Return the default when ``float()`` raises ``OverflowError`` (C11)."""
    assert _to_float(input_, default=-1) == -1


def test_to_int_and_to_float_own_exception_tuple() -> None:
    """Use an ``exception`` tuple from the caller as given (C11)."""
    with pytest.raises(OverflowError):
        _to_int(math.inf, default=-1, exception=(ValueError, TypeError))

    with pytest.raises(OverflowError):
        _to_float(10**400, default=-1, exception=(ValueError, TypeError))

    assert _to_int(math.inf, default=-1, exception=OverflowError) == -1


@pytest.mark.parametrize(
    ('input_', 'regexp'),
    [
        ('-5', r'[a-z]+'),
        ('42', r'id=(\d+)'),
        ('42', re.compile(r'id=(\d+)')),
        (' 7 ', r'x'),
        ('', r'\d+'),
        ('', re.compile(r'\d+')),
    ],
)
def test_to_int_regexp_without_match(
    input_: str, regexp: re.Pattern[str] | str
) -> None:
    """Return the default when the regexp is not in the string (C12)."""
    assert converters.to_int(input_, regexp=regexp, default=9) == 9
    # Not an exception that was caught: nothing is converted at all.
    assert converters.to_int(input_, 9, (), regexp) == 9


@pytest.mark.parametrize(
    ('input_', 'regexp'),
    [
        ('inf', True),
        ('infinity', True),
        (' NaN ', True),
        ('-inf', True),
        ('', True),
        ('1e5', r'[a-z]{2,}'),
        ('4.5', r'v=(\d+)'),
        ('4.5', re.compile(r'v=(\d+)')),
    ],
)
def test_to_float_regexp_without_match(
    input_: str, regexp: re.Pattern[str] | str | typing.Literal[True]
) -> None:
    """Return the default when the regexp is not in the string (C12)."""
    assert converters.to_float(input_, regexp=regexp, default=9) == 9
    assert converters.to_float(input_, 9, (), regexp) == 9


def test_to_int_and_to_float_regexp_bytes() -> None:
    """Treat ``bytes`` like ``str`` when the pattern can search it (C12)."""
    pattern: re.Pattern[bytes] = re.compile(rb'id=(\d+)')
    assert _to_int(b'id=42', regexp=pattern, default=-1) == 42
    assert _to_int(b'42', regexp=pattern, default=-1) == -1
    assert _to_float(b'id=42', regexp=pattern, default=-1) == 42.0
    assert _to_float(b'42', regexp=pattern, default=-1) == -1


def _byte_array(data: bytes) -> 'array.array[int]':
    """Hold ``data`` in an ``array.array`` of signed bytes."""
    return array.array('b', data)


@pytest.mark.parametrize(
    'make',
    [bytearray, memoryview, _byte_array],
    ids=['bytearray', 'memoryview', 'array'],
)
def test_to_int_and_to_float_regexp_other_buffers(
    make: typing.Callable[[bytes], object],
) -> None:
    """Convert other searchable input without a match, as 4.2.2 did.

    The default for input without the pattern is for ``str`` and ``bytes``
    only (C12, review CVF-05). Other input that a ``bytes`` pattern can
    search falls through to the conversion when the pattern is not in it.
    """
    pattern: re.Pattern[bytes] = re.compile(rb'id=(\d+)')
    assert _to_int(make(b'42'), default=-1, regexp=pattern) == 42
    assert _to_int(make(b'42'), -1, (), pattern) == 42
    assert _to_float(make(b'4.5'), default=-1, regexp=pattern) == 4.5
    assert _to_float(make(b'4.5'), -1, (), pattern) == 4.5
    # A match still supplies the value.
    assert _to_int(make(b'id=7'), default=-1, regexp=pattern) == 7
    assert _to_float(make(b'id=7'), default=-1, regexp=pattern) == 7.0
    # Empty input is converted as well, so ``float()`` refuses it.
    with pytest.raises(ValueError):
        _to_float(make(b''), -1, (), pattern)


class _TextOnly:
    """A search object for ``str`` alone, with a ``pattern`` of text."""

    pattern: str = 'label'

    def search(self, input_: object) -> None:
        if not isinstance(input_, str):
            raise TypeError('only text can be searched')


class _LabelledNoMatch:
    """A search object for any input, with a ``pattern`` of text."""

    pattern: str = 'label'

    def search(self, input_: object) -> None:
        return None


@pytest.mark.parametrize(
    ('input_', 'regexp'),
    [
        (b'', True),
        (b'', r'(\d+)'),
        (b'', re.compile(r'(\d+)')),
        ('', re.compile(rb'(\d+)')),
        (b'', _TextOnly()),
    ],
    ids=[
        'bytes, True',
        'bytes, str',
        'bytes, compiled str',
        'str, bytes',
        'bytes, text-only search object',
    ],
)
def test_to_int_empty_input_the_regexp_cannot_search(
    input_: str | bytes, regexp: object
) -> None:
    """Convert empty input that the regexp cannot search, as 4.2.2 did (R3-04).

    4.2.2 did not search empty input at all, so the conversion decided, and
    the caller's exception tuple and default with it.
    """
    to_int: typing.Any = converters.to_int
    assert (
        to_int(input_, default=9, exception=(ValueError,), regexp=regexp) == 9
    )
    # ``int()`` itself refuses empty input, which the tuple does not catch.
    with pytest.raises(ValueError):
        to_int(input_, default=9, exception=(TypeError,), regexp=regexp)


def test_to_int_empty_input_that_is_not_text() -> None:
    """Convert falsy input that is no text without a search, as 4.2.2 did."""
    assert converters.to_int(None, default=9, exception=(), regexp=True) == 9
    to_int: typing.Any = converters.to_int
    assert to_int(0, default=9, exception=(), regexp=True) == 0


@pytest.mark.parametrize(
    ('input_', 'searched'),
    [(None, 0), (bytearray(), 0), ('', 1), (b'', 1)],
    ids=['None', 'bytearray', 'str', 'bytes'],
)
def test_to_int_searches_only_an_empty_str_or_bytes(
    input_: object, searched: int
) -> None:
    """Call the search once for an empty ``str`` or ``bytes`` only.

    The docstring, the changelog and the guide name exactly these two
    (review CVF-R20-07). Other empty input is converted without a search.
    """
    calls: list[object] = []

    class Recording:
        def search(self, text: object) -> None:
            calls.append(text)

    to_int: typing.Any = converters.to_int
    to_int(
        input_,
        default=9,
        exception=(ValueError, TypeError),
        regexp=Recording(),
    )
    assert len(calls) == searched


def test_to_int_does_not_search_with_a_falsy_search_object() -> None:
    """Search only with a truthy search object, as 4.2.2 did (CVF-R21-07).

    A search object of your own whose ``bool()`` is false is never called,
    not even for an empty ``str``, and the input is converted as it is.
    """
    calls: list[object] = []

    class Falsy:
        def __bool__(self) -> bool:
            return False

        def search(self, text: object) -> None:
            calls.append(text)

    to_int: typing.Any = converters.to_int
    results: list[object] = [
        to_int(input_, default=9, exception=(ValueError,), regexp=Falsy())
        for input_ in ('', b'', '42')
    ]
    assert results == [9, 9, 42]
    assert calls == []


@pytest.mark.parametrize(
    'regexp', ['', re.compile('')], ids=['empty string', 'compiled empty']
)
def test_to_int_searches_with_an_empty_pattern(regexp: object) -> None:
    """Compile an empty pattern string, which is truthy and searches.

    ``regexp=''`` is compiled to a pattern, and a compiled pattern is
    truthy, so the input is searched (review CVF-R21-07). The empty match
    has no digits, so ``'42'`` gives the default where a conversion
    without a search would give ``42``, and so does ``''``.
    """
    to_int: typing.Any = converters.to_int
    results: list[object] = [
        to_int(input_, default=9, exception=(ValueError,), regexp=regexp)
        for input_ in ('42', '')
    ]
    assert results == [9, 9]


class _NoMatch:
    """A search object without a ``pattern``, which finds nothing."""

    def search(self, input_: object) -> None:
        return None


@pytest.mark.parametrize(
    ('input_', 'regexp'),
    [
        ('', True),
        ('', r'(\d+)'),
        (b'', re.compile(rb'(\d+)')),
        ('', _NoMatch()),
        (b'', _NoMatch()),
        (b'', _LabelledNoMatch()),
    ],
    ids=[
        'str, True',
        'str, str',
        'bytes, bytes',
        'str, search object',
        'bytes, search object',
        'bytes, search object with a text pattern',
    ],
)
def test_to_int_empty_input_the_regexp_can_search(
    input_: str | bytes, regexp: object
) -> None:
    """Return the default for empty input without the pattern (C12, R3-04).

    The search finds nothing, so the input is not converted and no
    exception is involved. A search object is asked, whatever its
    ``pattern`` attribute says (CVF-R8-02).
    """
    to_int: typing.Any = converters.to_int
    assert to_int(input_, default=9, exception=(), regexp=regexp) == 9


class _FalseMatch:
    """A search object that reports a miss with ``False``."""

    def search(self, input_: object) -> bool:
        return False


@pytest.mark.parametrize('exception', [(), (AttributeError,)])
def test_to_int_and_to_float_regexp_falsy_miss(
    exception: tuple[type[Exception], ...],
) -> None:
    """Treat a falsy search result as a miss, as 4.2.2 did (C12, CVF-R5-03).

    Text without a match gives the default, and other input without a match
    is converted as a whole, whatever falsy value the search returns.
    """
    to_int: typing.Any = converters.to_int
    to_float: typing.Any = converters.to_float
    regexp: _FalseMatch = _FalseMatch()
    assert to_int('42', -1, exception, regexp) == -1
    assert to_int(b'42', -1, exception, regexp) == -1
    assert to_float('4.5', -1, exception, regexp) == -1
    assert to_float(b'4.5', -1, exception, regexp) == -1
    assert to_int(bytearray(b'42'), -1, exception, regexp) == 42
    assert to_float(bytearray(b'4.5'), -1, exception, regexp) == 4.5


def test_to_int_and_to_float_regexp_unused_group() -> None:
    """Use the whole match when the chosen group took no part (C15)."""
    assert converters.to_int('12', regexp=r'(\d+)|(a)', default=-1) == 12
    assert converters.to_int('x12', regexp=r'(a)?\d+', default=-1) == 12
    assert converters.to_float('12', regexp=r'(a)?\d+', default=-1) == 12.0
    assert converters.to_float('12.5', regexp=r'(a)|[\d.]+', default=-1) == (
        12.5
    )


def test_to_int_and_to_float_regexp_empty_group() -> None:
    """Keep the default for a chosen group that matched nothing."""
    assert converters.to_int('12', regexp=r'(\d+)(x*)', default=-1) == -1
    assert converters.to_float('12', regexp=r'(x*)\d+', default=-1) == -1
    assert converters.to_int('12', regexp='', default=-1) == -1
    assert converters.to_float('12', regexp='', default=-1) == -1


def test_to_int_int_string_limit() -> None:
    """Pin the default for a string beyond the int string limit (C14)."""
    digits: str = '9' * 4301
    # 0 means no limit, which is also what an interpreter without the
    # setting has.
    limit: int = getattr(sys, 'get_int_max_str_digits', lambda: 0)()
    if 0 < limit < len(digits):
        assert converters.to_int(digits, default=-1) == -1
    else:
        assert converters.to_int(digits, default=-1) == 10**4301 - 1

    assert converters.to_int('9' * 400, default=-1) == 10**400 - 1


@pytest.mark.parametrize(
    ('value', 'n_prefixes', 'expected'),
    [
        (2**1024, 200, (16.0, 102)),
        (2**1100, 200, (1.0, 110)),
        (2**1024 - 1, 200, (16.0, 102)),
        (2**1100, 9, (2.0**1020, 8)),
        (10**400, 200, (10**400 / 2**1320, 132)),
    ],
    ids=['2**1024', '2**1100', '2**1024-1', '2**1100/9', '10**400'],
)
def test_scale_1024_int_beyond_float_range(
    value: int, n_prefixes: int, expected: tuple[float, int]
) -> None:
    """Divide an int exactly instead of converting it to float (C8)."""
    result = converters.scale_1024(value, n_prefixes)
    assert result == expected
    assert type(result[0]) is float


def test_scale_1024_scaled_int_beyond_float_range() -> None:
    """Keep ``OverflowError`` when the scaled value itself has no float."""
    with pytest.raises(OverflowError):
        converters.scale_1024(2**2000, 9)


class _IntegralStub:
    """An integer type that is not an ``int``, as ``numpy.int64`` is."""

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __index__(self) -> int:
        return self.value

    def __float__(self) -> float:
        return float(self.value)

    def __le__(self, other: int) -> bool:
        return self.value <= other

    def __lt__(self, other: int) -> bool:
        return self.value < other


numbers.Integral.register(_IntegralStub)


@pytest.mark.parametrize('power', range(1, 9))
def test_scale_1024_integral_type(power: int) -> None:
    """Give any ``numbers.Integral`` the exact comparison of an int (C10)."""
    boundary: int = 1024**power
    for value in (boundary - 1, boundary, boundary + 1):
        assert _scale_1024(_IntegralStub(value), 9) == converters.scale_1024(
            value, 9
        )

    assert _scale_1024(_IntegralStub(2**60 - 1), 9) == (1024.0, 5)
    assert _scale_1024(_IntegralStub(2**1024), 200) == (16.0, 102)


@pytest.mark.parametrize(
    ('value', 'n_prefixes', 'power'),
    [
        (math.inf, 9, 8),
        (math.inf, 200, 199),
        (math.inf, 1, 0),
        (math.inf, 0, 0),
        (math.inf, -1, 0),
        (decimal.Decimal('Infinity'), 9, 8),
        (decimal.Decimal('1E+400'), 200, 199),
        (Fraction(10**400), 9, 8),
    ],
    ids=repr,
)
def test_scale_1024_infinity(
    value: object, n_prefixes: int, power: int
) -> None:
    """Give infinity the largest prefix, never a negative one (C9)."""
    assert _scale_1024(value, n_prefixes) == (math.inf, power)


@pytest.mark.parametrize(
    'value',
    [
        math.nan,
        decimal.Decimal('NaN'),
        decimal.Decimal('-NaN'),
        decimal.Decimal('sNaN'),
        decimal.Decimal('-sNaN'),
        _Float(math.nan),
    ],
    ids=repr,
)
def test_scale_1024_nan(value: object) -> None:
    """Raise the C9 ``ValueError`` for every kind of nan (C9, R3-05).

    ``float()`` refuses a signalling Decimal nan with a message of its own,
    so a Decimal is asked whether it is a nan before the conversion.
    """
    with pytest.raises(ValueError, match=r'^cannot scale nan$'):
        _scale_1024(value, 9)


class _FloatOnly:
    """A number that only knows ``__float__``."""

    def __float__(self) -> float:
        return 2048.0


class _IndexOnly:
    """A number that only knows ``__index__`` and is no ``Integral``."""

    def __index__(self) -> int:
        return 2048


@pytest.mark.parametrize(
    'value',
    [
        '2048',
        b'2048',
        bytearray(b'2048'),
        memoryview(b'2048'),
        array.array('b', b'2048'),
        None,
        [2048],
    ],
    ids=[
        'str',
        'bytes',
        'bytearray',
        'memoryview',
        'array',
        'None',
        'list',
    ],
)
@pytest.mark.parametrize('n_prefixes', [3, 2.5])
def test_scale_1024_rejects_what_is_no_number(
    value: object, n_prefixes: typing.Any
) -> None:
    """Raise ``TypeError`` for text and bytes, as the comparison did (R8).

    ``float()`` reads text and every buffer, so the conversion of C9 alone
    would scale them. The value is judged before ``n_prefixes`` is.
    """
    scale: typing.Any = converters.scale_1024
    with pytest.raises(TypeError, match=r'^x must be a number, got '):
        scale(value, n_prefixes)


@pytest.mark.parametrize('value', [_FloatOnly(), _IndexOnly()])
def test_scale_1024_accepts_the_conversion_protocols(value: object) -> None:
    """Keep scaling a number that converts itself (R8)."""
    scale: typing.Any = converters.scale_1024
    assert scale(value, 3) == (2.0, 1)


def test_scale_1024_nan_message() -> None:
    """Name the problem in the ``ValueError`` for nan (C9)."""
    with pytest.raises(ValueError, match=r'^cannot scale nan$'):
        converters.scale_1024(math.nan, 9)


@pytest.mark.parametrize(
    'value',
    [decimal.Decimal('1E-400'), Fraction(1, 10**400)],
    ids=repr,
)
def test_scale_1024_rounds_to_zero(value: object) -> None:
    """Return zero unscaled for a number that rounds to ``0.0`` (C9)."""
    result = _scale_1024(value, 9)
    assert result == (0.0, 0)
    assert type(result[0]) is float


@pytest.mark.parametrize(
    ('value', 'n_prefixes', 'expected'),
    [
        (-2048, 3, (-2.0, 1)),
        (-2048.0, 3, (-2.0, 1)),
        (-(2**40), 9, (-1.0, 4)),
        (-1, 9, (-1.0, 0)),
        (-0.5, 9, (-0.5, 0)),
        (-2048, 0, (-2048.0, 0)),
        (-(2**1024), 200, (-16.0, 102)),
        (decimal.Decimal(-2048), 3, (-2.0, 1)),
        (-math.inf, 9, (-math.inf, 8)),
        (-math.inf, 1, (-math.inf, 0)),
        (-math.inf, 0, (-math.inf, 0)),
        (-math.inf, -1, (-math.inf, 0)),
        (decimal.Decimal('-Infinity'), 9, (-math.inf, 8)),
        (Fraction(-(10**400)), 9, (-math.inf, 8)),
    ],
    ids=[
        '-2048',
        '-2048.0',
        '-2**40',
        '-1',
        '-0.5',
        'no prefixes',
        '-2**1024',
        'Decimal(-2048)',
        '-inf',
        '-inf one prefix',
        '-inf no prefixes',
        '-inf negative prefixes',
        'Decimal(-Infinity)',
        'Fraction(-10**400)',
    ],
)
def test_scale_1024_negative(
    value: object, n_prefixes: int, expected: tuple[float, int]
) -> None:
    """Scale the size of a negative number and restore its sign (C17)."""
    assert _scale_1024(value, n_prefixes) == expected


@pytest.mark.parametrize('power', range(1, 9))
def test_scale_1024_negative_mirrors_positive(power: int) -> None:
    """Give a negative number the prefix of its positive twin (C17)."""
    boundary: int = 1024**power
    value: int | float
    for value in (
        boundary - 1,
        boundary,
        boundary + 1,
        math.nextafter(float(boundary), 0.0),
        float(boundary),
    ):
        scaled, used = converters.scale_1024(value, 9)
        assert converters.scale_1024(-value, 9) == (-scaled, used)


def test_scale_1024_negative_zero() -> None:
    """Keep the sign of a negative zero, as 4.2.2 did."""
    scaled, power = converters.scale_1024(-0.0, 9)
    assert (scaled, power) == (0.0, 0)
    assert math.copysign(1.0, scaled) == -1.0


@pytest.mark.parametrize('n_prefixes', [2.5, 3.0, math.inf, math.nan, '3'])
def test_scale_1024_n_prefixes_must_be_an_integer(n_prefixes: object) -> None:
    """Raise ``TypeError`` for an ``n_prefixes`` that is no integer (C17).

    The message names the parameter and its value, and the error of
    ``operator.index`` is its cause (CVF-R6-04).
    """
    with pytest.raises(TypeError) as exc_info:
        _scale_1024(2**30, n_prefixes)

    assert str(exc_info.value) == (
        f'n_prefixes must be an integer, got {n_prefixes!r}'
    )
    assert isinstance(exc_info.value.__cause__, TypeError)


def test_scale_1024_n_prefixes_beyond_the_int_digit_limit(
    int_digit_limit: bool,
) -> None:
    """Name an ``n_prefixes`` that CPython cannot write (CVF-R6-04)."""
    huge: Fraction = Fraction(10**5000)
    shown: str = _HUGE_FRACTION if int_digit_limit else repr(huge)
    with pytest.raises(TypeError) as exc_info:
        _scale_1024(2**30, huge)

    assert str(exc_info.value) == f'n_prefixes must be an integer, got {shown}'
    assert isinstance(exc_info.value.__cause__, TypeError)


def test_scale_1024_n_prefixes_integer_types() -> None:
    """Read ``n_prefixes`` with ``operator.index`` (C17)."""
    assert _scale_1024(2**30, _IntegralStub(3)) == (1024.0, 2)
    assert converters.scale_1024(2**30, True) == (float(2**30), 0)


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ((1, -5, -5, 0, 1), 'Input range (-5 to -5) is empty'),
        ((1, 0, 1, -5, -5), 'Output range (-5 to -5) is empty'),
        (
            (decimal.Decimal(1), -5, -5, 0, 1),
            'Input range (-5 to -5) is empty',
        ),
        (
            (decimal.Decimal(1), 0, 1, decimal.Decimal('-5.0'), -5),
            'Output range (-5.0 to -5) is empty',
        ),
    ],
)
def test_remap_empty_range_message(
    arguments: tuple[typing.Any, ...], message: str
) -> None:
    """Separate the bounds of an empty range with a word (C16)."""
    with pytest.raises(ValueError) as exc_info:
        converters.remap(*arguments)

    assert str(exc_info.value) == message


@pytest.mark.parametrize(
    'arguments',
    [(1.0, -5, -5.0, 0, 1), (1.0, 0, 1, -5, -5.0)],
)
def test_remap_empty_range_float(arguments: tuple[float, ...]) -> None:
    """Raise ``ValueError`` for an empty range on the float path."""
    with pytest.raises(ValueError, match=r'range \(.*\) is empty$'):
        converters.remap(*arguments)


@pytest.mark.parametrize(
    ('arguments', 'name'),
    [
        ((decimal.Decimal('1'), 0, 'abc', 0, 1), 'old_max'),
        (('abc', 0, 1, 0, decimal.Decimal('1')), 'value'),
        ((decimal.Decimal('1'), 0, 1, '', 1), 'new_min'),
    ],
)
def test_remap_decimal_rejects_text(
    arguments: tuple[typing.Any, ...], name: str
) -> None:
    """Raise ``ValueError`` for text that is no number, as ints do (C16)."""
    with pytest.raises(ValueError) as exc_info:
        _remap(*arguments)

    assert not isinstance(exc_info.value, decimal.DecimalException)
    assert str(exc_info.value).startswith(f'{name} must be a number, got ')
    assert isinstance(exc_info.value.__cause__, decimal.InvalidOperation)


def test_remap_decimal_rounds_to_context_precision() -> None:
    """Pin the documented rounding of the Decimal path (C16)."""
    value: decimal.Decimal = decimal.Decimal(
        '12345678901234567890123456789012345.5'
    )
    assert converters.remap(value, 0, 1, 0, 1) == decimal.Decimal(
        '1.234567890123456789012345679E+34'
    )
    assert _remap(decimal.Decimal(1), '0', '4', 0, 1) == decimal.Decimal(
        '0.25'
    )


class _RealStub:
    """A real number that is not a ``float``, as ``numpy.float32`` is."""

    def __init__(self, value: float) -> None:
        self.value: float = value

    def __float__(self) -> float:
        return self.value

    def __int__(self) -> int:
        return int(self.value)


numbers.Real.register(_RealStub)


class _RationalStub(_RealStub):
    """A rational number that is neither an ``int`` nor a ``Fraction``."""


numbers.Rational.register(_RationalStub)


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((0.5, 0, 1, 0, 100), 50.0),
        ((_RationalStub(0.5), 0, 1, 0, 100), 50.0),
        ((decimal.Decimal('0.5'), 0, 1, 0, 100), decimal.Decimal('50.0')),
    ],
    ids=['float', 'rational that needs the lookup', 'Decimal with ints'],
)
def test_remap_while_fractions_is_being_imported(
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[typing.Any, ...],
    expected: float | decimal.Decimal,
) -> None:
    """Remap while another thread is importing ``fractions`` (C2, R1).

    Python lists a module in ``sys.modules`` before its body has run, so the
    module can be there without its ``Fraction`` class.
    """
    monkeypatch.setitem(
        sys.modules, 'fractions', types.ModuleType('fractions')
    )

    result: typing.Any = _remap(*arguments)

    assert result == expected
    assert type(result) is type(expected)


class _ModuleTable:
    """A stand-in for ``sys.modules`` that counts its lookups."""

    def __init__(self) -> None:
        self.lookups: list[str] = []

    def get(self, name: str) -> types.ModuleType | None:
        self.lookups.append(name)
        return sys.modules.get(name)


def test_remap_looks_fractions_up_only_for_a_rational(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip the module lookup for a number that cannot be a Fraction (R1).

    No Fraction has been copied yet, so the first one is told by the slots
    of its class, which looks no module up (review CVF-R13-04). After that
    ``remap`` knows a plain Fraction by its type, and neither it nor a
    plain int or float looks anything up (host ruling
    HOST-R11-PERF-LOOKUP).
    """
    monkeypatch.setattr(converters, '_fraction_parts', [])
    table: _ModuleTable = _ModuleTable()
    monkeypatch.setattr(
        converters,
        'sys',
        types.SimpleNamespace(modules=table, float_info=sys.float_info),
    )

    plain: float = converters.remap(0.5, 0.0, 1.0, 0.0, 100.0)
    exact: decimal.Decimal = converters.remap(
        decimal.Decimal('0.5'), 0.0, 1.0, 0.0, decimal.Decimal(100)
    )
    assert plain == 50.0
    assert exact == decimal.Decimal('50.0')
    assert table.lookups == []

    # The first Fraction fills the cache that the calls below rely on.
    first: float = _remap(Fraction(1, 2), 0.0, 1.0, 0.0, 100.0)
    assert first == 50.0
    assert table.lookups == []
    parts: list[typing.Any] = vars(converters)['_fraction_parts']
    assert parts[0][0] is Fraction

    # A warm Fraction is known by its type, so its class is not looked for.
    searched: list[type] = []
    monkeypatch.setattr(converters, '_fraction_class', searched.append)
    cached: float = _remap(Fraction(1, 4), 0, 1, 0, 100)
    whole: float = converters.remap(5, 0, 10, 0, 100)
    half: float = converters.remap(0.5, 0, 1, 0, 100)
    assert (cached, whole, half) == (25.0, 50, 50.0)
    assert searched == []
    assert table.lookups == []


class _Unrelated:
    """A class that is no Fraction, to stand in for a stale cached type."""


def test_remap_with_a_stale_fraction_type() -> None:
    """Miss the exact-type test when the cached type is stale.

    A ``Fraction`` of an earlier load of ``fractions`` is not the class of
    a new Fraction, so the Fraction takes the checked path, gets the right
    result, and the parts are bound again (host ruling
    HOST-R11-PERF-LOOKUP).
    """
    stale: tuple[type[object], None, None, None, None] = (
        _Unrelated,
        None,
        None,
        None,
        None,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(converters, '_fraction_parts', [stale])
        value: float = _remap(Fraction(1, 2), 0, 1, 0, 100)
        bound: float = _remap(0, Fraction(-1), 1, 0, 100)
        assert (value, bound) == (50.0, 50.0)
        parts: list[typing.Any] = vars(converters)['_fraction_parts']
        assert parts[0][0] is Fraction


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((_RealStub(0.5), 0, 1, 0, 100), 50.0),
        ((_RealStub(0.1), 0, _RealStub(1.0), 0, _RealStub(10.0)), 1.0),
        ((5, 0, 10, 0, _RealStub(100.0)), 50.0),
        ((Fraction(1, 2), 0, 1, 0, 100), 50.0),
        ((Fraction(3, 2), Fraction(0), Fraction(3), 0, 100), 50.0),
        ((1, 0, 3, 0, Fraction(3, 2)), 0.5),
    ],
    ids=[
        'real value',
        'real bounds',
        'real new_max',
        'Fraction value',
        'Fraction bounds',
        'Fraction new_max',
    ],
)
def test_remap_real_number_takes_float_path(
    arguments: tuple[typing.Any, ...], expected: float
) -> None:
    """Never cut a real number that is no ``float`` to an int (C2)."""
    result = _remap(*arguments)
    assert result == expected
    assert type(result) is float


def test_remap_fraction_next_to_decimal() -> None:
    """Divide a Fraction out at the precision of the context (C2)."""
    result = _remap(Fraction(1, 2), 0, 1, 0, decimal.Decimal(100))
    assert result == decimal.Decimal('50.0')
    assert type(result) is decimal.Decimal
    assert result.as_tuple().exponent == -1

    with decimal.localcontext() as context:
        context.prec = 5
        third = _remap(Fraction(1, 3), 0, 1, 0, decimal.Decimal(1))
        assert str(third) == '0.33333'
        assert context.flags[decimal.Inexact]

        assert _remap(
            decimal.Decimal(1), Fraction(0), Fraction(3), 0, 1
        ) == decimal.Decimal('0.33333')


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((True, 0, 2, 0, 100), 50),
        ((_IntegralStub(5), 0, 10, 0, 100), 50),
        (('5', 0, 10, 0, 100), 50),
        ((7, 0, 2, 0, 3), 10),
    ],
    ids=['bool', 'integral type', 'str', 'floor division'],
)
def test_remap_keeps_int_path(
    arguments: tuple[typing.Any, ...], expected: int
) -> None:
    """Keep int arithmetic for integers and for text, as in 4.2.2 (C2)."""
    result = _remap(*arguments)
    assert result == expected
    assert type(result) is int


def test_remap_text_on_the_float_path() -> None:
    """Convert text with ``float()`` next to a float, as in 4.2.2."""
    assert _remap('0.5', 0, 1, 0, 100.0) == 50.0
    with pytest.raises(ValueError, match='invalid literal for int'):
        _remap('0.5', 0, 1, 0, 100)


def test_remap_does_not_import_fractions() -> None:
    """Keep ordinary calls free of the ``fractions`` import."""
    code: str = (
        'import sys, decimal\n'
        'from python_utils import converters\n'
        'converters.remap(0.5, 0, 1, 0, 100)\n'
        'converters.remap(5, 0, 10, 0, 100)\n'
        "converters.remap(decimal.Decimal('0.5'), 0, 1, 0, 100)\n"
        "print('fractions' in sys.modules)\n"
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        capture_output=True,
        text=True,
        env={**os.environ, 'PYTHONPATH': os.pathsep.join(sys.path)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'False'


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ((0.5, math.inf, math.inf, 0.0, 1.0), 'old_min must be finite'),
        ((0.5, 0.0, math.inf, 0.0, 1.0), 'old_max must be finite, got inf'),
        ((0.5, -math.inf, 0.0, 0.0, 1.0), 'old_min must be finite, got -inf'),
        ((0.5, 0.0, 1.0, math.inf, math.inf), 'new_min must be finite'),
        ((0.0, 0.0, 1.0, 0.0, math.inf), 'new_max must be finite, got inf'),
        ((0.5, math.nan, math.nan, 0.0, 1.0), 'old_min must be finite'),
        ((0.5, 0.0, 1.0, math.nan, 1.0), 'new_min must be finite, got nan'),
        ((0.5, 0, 1, 0, math.nan), 'new_max must be finite, got nan'),
        (
            (decimal.Decimal('0.5'), decimal.Decimal('Infinity'), 1, 0, 1),
            "old_min must be finite, got Decimal('Infinity')",
        ),
        (
            (
                decimal.Decimal('0.5'),
                decimal.Decimal('Infinity'),
                decimal.Decimal('Infinity'),
                0,
                1,
            ),
            'old_min must be finite',
        ),
        (
            (decimal.Decimal('0'), 0.0, 1.0, 0, math.inf),
            "new_max must be finite, got Decimal('Infinity')",
        ),
        (
            (
                decimal.Decimal('0.5'),
                decimal.Decimal('NaN'),
                decimal.Decimal('NaN'),
                0,
                1,
            ),
            "old_min must be finite, got Decimal('NaN')",
        ),
        (
            (decimal.Decimal('0.5'), 0, decimal.Decimal('sNaN'), 0, 1),
            "old_max must be finite, got Decimal('sNaN')",
        ),
        (
            (decimal.Decimal('0.5'), 0, 1, decimal.Decimal('-Infinity'), 1),
            "new_min must be finite, got Decimal('-Infinity')",
        ),
    ],
)
def test_remap_rejects_nonfinite_bound(
    arguments: tuple[typing.Any, ...], message: str
) -> None:
    """Raise ``ValueError`` for a nan or infinite bound on both paths (C7)."""
    with pytest.raises(ValueError) as exc_info:
        converters.remap(*arguments)

    assert not isinstance(exc_info.value, ArithmeticError)
    assert str(exc_info.value).startswith(message)


#: The parameters of ``remap``, in argument order.
_REMAP_PARAMETERS: tuple[str, ...] = (
    'value',
    'old_min',
    'old_max',
    'new_min',
    'new_max',
)


@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'no trap'])
@pytest.mark.parametrize('position', range(1, 5), ids=_REMAP_PARAMETERS[1:])
@pytest.mark.parametrize(
    ('bound', 'shown'),
    [
        (math.inf, "Decimal('Infinity')"),
        (-math.inf, "Decimal('-Infinity')"),
        (math.nan, "Decimal('NaN')"),
    ],
    ids=['inf', '-inf', 'nan'],
)
def test_remap_decimal_nonfinite_float_bound_whatever_the_trap(
    bound: float, shown: str, position: int, trapped: bool
) -> None:
    """Reject a nan or infinite float bound with any trap (C7, CVF-R6-01).

    With ``FloatOperation`` trapped, ``decimal.Decimal(float('inf'))``
    raises that signal, which must not decide what ``remap`` does with the
    bound. The caller's context sees the flag, as when it reads the float.
    """
    name: str = _REMAP_PARAMETERS[position]
    arguments: list[typing.Any] = [
        decimal.Decimal(number) for number in (1, 0, 2, 0, 1)
    ]
    arguments[position] = bound

    with decimal.localcontext() as context:
        context.traps[decimal.FloatOperation] = trapped
        context.clear_flags()
        with pytest.raises(ValueError) as exc_info:
            _remap(*arguments)

        assert context.flags[decimal.FloatOperation]

    assert not isinstance(exc_info.value, ArithmeticError)
    assert str(exc_info.value) == f'{name} must be finite, got {shown}'


@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'no trap'])
@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        (
            (decimal.Decimal(1), math.inf, 'abc', 0, 1),
            "old_max must be a number, got 'abc'",
        ),
        (
            (decimal.Decimal(1), 0, 1, decimal.Decimal('NaN'), math.inf),
            "new_min must be finite, got Decimal('NaN')",
        ),
    ],
    ids=['text after', 'decimal nan before'],
)
def test_remap_decimal_nonfinite_float_bound_keeps_the_order(
    arguments: tuple[typing.Any, ...], message: str, trapped: bool
) -> None:
    """Report the same argument with and without the trap (CVF-R6-01).

    Every argument is read before the bounds are checked, so text that is
    no number is reported first, and the bounds in their order after that.
    """
    with decimal.localcontext() as context:
        context.traps[decimal.FloatOperation] = trapped
        with pytest.raises(ValueError) as exc_info:
            _remap(*arguments)

    assert str(exc_info.value) == message


def test_remap_decimal_float_keeps_the_float_operation_trap() -> None:
    """Keep the signal of 4.2.2 for a finite float or a float value (C7).

    A finite float bound is read as in 4.2.2, before the bounds are
    checked, so it signals even next to a bound that is infinite.
    """
    with decimal.localcontext() as context:
        context.traps[decimal.FloatOperation] = True
        with pytest.raises(decimal.FloatOperation):
            _remap(decimal.Decimal(1), 0, 2.0, 0, 1)

        with pytest.raises(decimal.FloatOperation):
            _remap(math.inf, 0, 2, 0, decimal.Decimal(1))

        with pytest.raises(decimal.FloatOperation):
            _remap(decimal.Decimal(1), math.inf, 0.5, 0, 1)

    with decimal.localcontext() as context:
        context.traps[decimal.FloatOperation] = False
        context.clear_flags()
        assert _remap(decimal.Decimal(1), 0, 2.0, 0, 1) == decimal.Decimal(
            '0.5'
        )
        assert context.flags[decimal.FloatOperation]


@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'no trap'])
@pytest.mark.parametrize('position', range(5), ids=_REMAP_PARAMETERS)
@pytest.mark.parametrize('text', ['abc', '', '1.2.3', '0x10'])
def test_remap_decimal_rejects_text_whatever_the_trap(
    text: str, position: int, trapped: bool
) -> None:
    """Reject text that is no number with any trap setting (C16, R3).

    With ``InvalidOperation`` untrapped, ``decimal.Decimal('abc')`` is a
    quiet NaN, which must not decide what ``remap`` does with the text.
    """
    name: str = _REMAP_PARAMETERS[position]
    arguments: list[typing.Any] = [
        decimal.Decimal(number) for number in (1, 0, 1, 0, 1)
    ]
    arguments[position] = text

    with decimal.localcontext() as context:
        context.traps[decimal.InvalidOperation] = trapped
        context.clear_flags()
        with pytest.raises(ValueError) as exc_info:
            _remap(*arguments)

        # The caller's context sees the signal, as when it reads the text.
        assert context.flags[decimal.InvalidOperation]

    assert not isinstance(exc_info.value, ArithmeticError)
    assert str(exc_info.value) == f'{name} must be a number, got {text!r}'
    assert isinstance(exc_info.value.__cause__, decimal.InvalidOperation)


class _UnshowableText(str):
    """Text whose ``repr`` raises an error that is no ``ValueError``."""

    def __repr__(self) -> str:
        raise RuntimeError('no text for this value')


@pytest.mark.parametrize('position', range(5), ids=_REMAP_PARAMETERS)
def test_remap_decimal_rejects_text_that_cannot_be_shown(
    position: int,
) -> None:
    """Raise the ``ValueError`` for text without a repr (C16, CVF-R7-02).

    Writing the text for the message raised an error of its own, which took
    the place of the ``ValueError`` about the argument. The text is written
    with ``str.__repr__``, so the ``__repr__`` of the subclass plays no part
    (R9-ERROR-01).
    """
    name: str = _REMAP_PARAMETERS[position]
    arguments: list[typing.Any] = [
        decimal.Decimal(number) for number in (1, 0, 1, 0, 1)
    ]
    arguments[position] = _UnshowableText('abc')
    with pytest.raises(ValueError) as exc_info:
        _remap(*arguments)

    assert str(exc_info.value) == f"{name} must be a number, got 'abc'"
    assert isinstance(exc_info.value.__cause__, decimal.InvalidOperation)


@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'no trap'])
@pytest.mark.parametrize('text', ['NaN', 'sNaN', 'Infinity'])
def test_remap_decimal_nonfinite_text_is_a_nonfinite_number(
    text: str, trapped: bool
) -> None:
    """Treat the text of a nan or infinity as that number (C7, R3)."""
    with decimal.localcontext() as context:
        context.traps[decimal.InvalidOperation] = trapped
        with pytest.raises(
            ValueError,
            match=rf"^old_max must be finite, got Decimal\('{text}'\)$",
        ):
            _remap(decimal.Decimal(1), 0, text, 0, 1)

        if text != 'sNaN':
            # A value is left to the arithmetic, as in 4.2.2.
            expected: decimal.Decimal = decimal.Decimal(text)
            result: decimal.Decimal = _remap(text, 0, 1, 0, decimal.Decimal(1))
            assert str(result) == str(expected)


def test_remap_decimal_long_text_keeps_its_digits() -> None:
    """Read text exactly, whatever the precision of a context (C16, R3)."""
    text: str = '0.' + '1' * 60
    with decimal.localcontext() as context:
        context.prec = 100
        assert _remap(text, 0, 1, 0, decimal.Decimal(1)) == decimal.Decimal(
            text
        )


def test_remap_decimal_nonfinite_value_keeps_its_result() -> None:
    """Leave a nan or infinite Decimal ``value`` to the arithmetic (C7)."""
    nan = converters.remap(decimal.Decimal('NaN'), 0, 1, 0, 1)
    assert nan.is_nan()
    assert converters.remap(
        decimal.Decimal('Infinity'), 0, 1, 0, 1
    ) == decimal.Decimal('Infinity')
    assert converters.remap(
        decimal.Decimal('Infinity'), 0, 1, 1, 0
    ) == decimal.Decimal('-Infinity')
    with pytest.raises(decimal.InvalidOperation):
        converters.remap(decimal.Decimal('sNaN'), 0, 1, 0, 1)


_DECIMAL_EDGE: decimal.Decimal = decimal.Decimal('9E+999999')
#: The largest power of ten of the default context.
_DECIMAL_TENTH: decimal.Decimal = decimal.Decimal('1E+999999')
_DECIMAL_BELOW_ETINY: tuple[decimal.Decimal, decimal.Decimal] = (
    decimal.Decimal('1E-2000000'),
    decimal.Decimal('2E-2000000'),
)


@pytest.mark.parametrize(
    ('arguments', 'untrapped'),
    [
        (('Infinity', 0, 1, -_DECIMAL_EDGE, _DECIMAL_EDGE), 'Infinity'),
        (('NaN', 0, 1, -_DECIMAL_EDGE, _DECIMAL_EDGE), 'NaN'),
        (('Infinity', -_DECIMAL_EDGE, _DECIMAL_EDGE, 0, 1), 'NaN'),
        (('NaN', -_DECIMAL_EDGE, _DECIMAL_EDGE, 0, 1), 'NaN'),
        (
            (
                '-Infinity',
                -_DECIMAL_EDGE,
                _DECIMAL_EDGE,
                -_DECIMAL_EDGE,
                _DECIMAL_EDGE,
            ),
            'NaN',
        ),
        (('sNaN', 0, 1, -_DECIMAL_EDGE, _DECIMAL_EDGE), 'NaN'),
    ],
    ids=[
        'infinity, new range',
        'nan, new range',
        'infinity, old range',
        'nan, old range',
        'negative infinity, both ranges',
        'signalling nan, new range',
    ],
)
def test_remap_decimal_nonfinite_value_keeps_overflow_of_bounds(
    arguments: tuple[typing.Any, ...], untrapped: str
) -> None:
    """Keep the 4.2.2 signal for bounds whose difference overflows (R7).

    The expected outcomes were recorded from 4.2.2: the subtraction of the
    bounds overflows in the context of the caller, whatever the value is.
    """
    value: decimal.Decimal = decimal.Decimal(arguments[0])
    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(decimal.Overflow):
            _remap(value, *arguments[1:])

        assert context.flags[decimal.Overflow]

    with decimal.localcontext(decimal.Context()) as context:
        context.clear_traps()
        result: decimal.Decimal = _remap(value, *arguments[1:])
        assert str(result) == untrapped
        assert context.flags[decimal.Overflow]


def test_remap_decimal_nonfinite_value_keeps_underflow_of_bounds() -> None:
    """Keep the 4.2.2 outcome for bounds whose difference underflows (R7).

    The difference rounds to zero in the context of the caller, which 4.2.2
    called an empty range for every value. A finite value is remapped in a
    wider exponent range since C5, a nan or infinite one is not.
    """
    low: decimal.Decimal
    high: decimal.Decimal
    low, high = _DECIMAL_BELOW_ETINY
    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(
            ValueError, match=r'^Input range \(.* to .*\) is empty$'
        ):
            converters.remap(decimal.Decimal('NaN'), low, high, 0, 1)

        assert context.flags[decimal.Underflow]

    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(
            ValueError, match=r'^Output range \(.* to .*\) is empty$'
        ):
            converters.remap(decimal.Decimal('Infinity'), 0, 1, low, high)

        assert context.flags[decimal.Underflow]

    with decimal.localcontext(decimal.Context()) as context:
        context.traps[decimal.Underflow] = True
        with pytest.raises(decimal.Underflow):
            converters.remap(decimal.Decimal('NaN'), low, high, 0, 1)


def test_remap_decimal_nonfinite_value_subtracts_before_it_compares() -> None:
    """Keep the order of 4.2.2: both subtractions, then the empty range (R7).

    Equal bounds next to bounds whose difference overflows raised
    ``decimal.Overflow`` in 4.2.2, and the empty range only with that trap
    switched off.
    """
    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(decimal.Overflow):
            converters.remap(
                decimal.Decimal('Infinity'),
                5,
                5,
                -_DECIMAL_EDGE,
                _DECIMAL_EDGE,
            )

        context.traps[decimal.Overflow] = False
        context.clear_flags()
        with pytest.raises(
            ValueError, match=r'^Input range \(5 to 5\) is empty$'
        ):
            converters.remap(
                decimal.Decimal('Infinity'),
                5,
                5,
                -_DECIMAL_EDGE,
                _DECIMAL_EDGE,
            )

        assert context.flags[decimal.Overflow]


def test_remap_decimal_nonfinite_value_keeps_flags() -> None:
    """Set the flags of the 4.2.2 arithmetic on the caller's context (R7)."""
    with decimal.localcontext(decimal.Context()) as context:
        assert converters.remap(
            decimal.Decimal('Infinity'),
            0,
            3,
            0,
            decimal.Decimal('1.0000000000000000000000000000001'),
        ) == decimal.Decimal('Infinity')
        assert context.flags[decimal.Inexact]
        assert context.flags[decimal.Rounded]
        assert not context.flags[decimal.Overflow]


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((10**400, 0.0, 10**400, 0, 100), 100.0),
        ((2**1024, 0, 2**1025, 0.0, 1.0), 0.5),
        ((Fraction(10**400), 0, 10**400, 0, 100), 100.0),
        ((5, 0, 10, 0.0, 10**400), math.inf),
        ((5, 0, 10, 0.0, -(10**400)), -math.inf),
        ((2**53 + 1, 2**53, 2**53 + 1, 0.0, 1.0), 1.0),
        ((0.5, 0.0, 1.0, 2**53 + 1, 2**53), float(2**53)),
        ((2**53 + 1, 2**53, 2**53 + 2, 0.0, 1.0), 0.5),
    ],
    ids=[
        'huge value and bound',
        'huge ints',
        'huge Fraction',
        'result overflows',
        'result overflows downwards',
        'collapsed input range',
        'collapsed output range',
        'collapsed offset',
    ],
)
def test_remap_beyond_float_precision(
    arguments: tuple[typing.Any, ...], expected: float
) -> None:
    """Remap exactly what the conversion to float would lose (C6)."""
    result = _remap(*arguments)
    assert result == expected
    assert type(result) is float


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ((1.0, '0', 0, 0.0, 1.0), 'Input range (0.0 to 0) is empty'),
        ((1.0, -5, -5.0, 0, 1), 'Input range (-5 to -5.0) is empty'),
        (
            (1.0, 0, 1, Fraction(1, 2), 0.5),
            'Output range (1/2 to 0.5) is empty',
        ),
        (
            (1.0, 10**400, 10**400, 0, 1),
            f'Input range ({10**400} to {10**400}) is empty',
        ),
    ],
    ids=['text', 'int and float', 'Fraction and float', 'huge ints'],
)
def test_remap_exact_bounds_decide_an_empty_range(
    arguments: tuple[typing.Any, ...], message: str
) -> None:
    """Compare the bounds before anything is rounded (C6)."""
    with pytest.raises(ValueError) as exc_info:
        _remap(*arguments)

    assert str(exc_info.value) == message


#: The text that an error message has for ``10**5000``, an int that CPython
#: refuses to write with its default limit of 4300 digits.
_HUGE: str = f'<int of {(10**5000).bit_length()} bits>'
#: A Fraction is written from its numerator and denominator, and one that
#: CPython cannot write is labelled by its type (R9-ERROR-01).
_HUGE_FRACTION: str = '<Fraction with too many digits to show>'


@pytest.fixture(params=int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def int_digit_limit(request: pytest.FixtureRequest) -> typing.Iterator[bool]:
    """Run a test with the default int string limit of CPython and without.

    Yields whether the limit is in force. An interpreter without the setting
    (CPython before 3.10.7) has no limit, so there both runs are without.
    """
    limit: int = request.param
    with int_digits.int_digit_limit(limit) as limited:
        yield limited


def test_int_digit_limit_without_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the block unchanged where ``sys`` has no setting (R3-06)."""
    int_digits.without_the_setting(monkeypatch)
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited is False

    assert not hasattr(sys, 'set_int_max_str_digits')


def test_int_digit_limit_restores_the_setting() -> None:
    """Report the limit and put the setting back afterwards (R3-06)."""
    getter: typing.Callable[[], int] | None = getattr(
        sys, 'get_int_max_str_digits', None
    )
    if getter is None:
        # An interpreter without the setting: the other test covers it.
        with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
            assert limited is False
        return

    before: int = getter()
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited is True
        assert getter() == int_digits.DEFAULT_LIMIT

    with int_digits.int_digit_limit(0) as limited:
        assert limited is False
        assert getter() == 0

    assert getter() == before


#: Stand-ins for numbers that pytest could not write in a test id either.
_HUGE_NUMBERS: dict[str, typing.Callable[[], object]] = {
    'n': lambda: 10**5000,
    'n/1': lambda: Fraction(10**5000),
    '1/n': lambda: Fraction(1, 10**5000),
    '2/n': lambda: Fraction(2, 10**5000),
    'nan': lambda: decimal.Decimal('NaN'),
    'one': lambda: decimal.Decimal(1),
}


def _huge_arguments(arguments: tuple[object, ...]) -> list[object]:
    """Replace the stand-ins of ``_HUGE_NUMBERS`` by their numbers."""
    return [
        _HUGE_NUMBERS[argument]() if isinstance(argument, str) else argument
        for argument in arguments
    ]


def _written_range(message: str, values: list[object]) -> str:
    """Write the message about an empty range with both bounds in full."""
    side: str = message.split(' ', 1)[0]
    bounds: list[object] = values[1:3] if side == 'Input' else values[3:5]
    return f'{side} range ({bounds[0]} to {bounds[1]}) is empty'


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ((1.0, 'n', 'n', 0.0, 1.0), 'Input range (H to H) is'),
        ((1.0, 0.0, 1.0, 'n', 'n'), 'Output range (H to H) is'),
        ((1, 'n', 'n', 0, 1), 'Input range (H to H) is'),
        ((1, 0, 1, 'n', 'n'), 'Output range (H to H) is'),
        ((1.0, 'n/1', 'n', 0, 1), 'Input range (F to H) is'),
        ((math.inf, '1/n', '2/n', 0.0, 1.0), 'Input range (F to F) is'),
        ((math.nan, 0.0, 1.0, '1/n', 0), 'Output range (F to 0) is'),
    ],
    ids=[
        'float path, input',
        'float path, output',
        'int path, input',
        'int path, output',
        'float path, Fraction',
        'nan or inf value, input',
        'nan or inf value, output',
    ],
)
def test_remap_empty_range_of_bounds_beyond_the_int_digit_limit(
    arguments: tuple[object, ...], message: str, int_digit_limit: bool
) -> None:
    """Report an empty range whose bounds CPython cannot write (R10).

    Writing such an int raises a ``ValueError`` of its own, which took the
    place of the message about the range. Without the limit the bounds are
    written in full (R3-06).
    """
    values: list[object] = _huge_arguments(arguments)
    expected: str = (
        message.replace('H', _HUGE).replace('F', _HUGE_FRACTION) + ' empty'
        if int_digit_limit
        else _written_range(message, values)
    )
    with pytest.raises(ValueError) as exc_info:
        _remap(*values)

    assert str(exc_info.value) == expected


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        (('one', 'n/1', 'n', 0, 1), 'Input range (F to D) is'),
        (('one', 0, 1, 'n/1', 'n/1'), 'Output range (F to F) is'),
        (('nan', 'n/1', 'n/1', 0, 1), 'Input range (F to F) is'),
        (('nan', 0, 1, 'n/1', 'n/1'), 'Output range (F to F) is'),
    ],
    ids=[
        'input',
        'output',
        'nan or inf value, input',
        'nan or inf value, output',
    ],
)
def test_remap_decimal_empty_range_of_bounds_beyond_the_int_digit_limit(
    arguments: tuple[object, ...], message: str, int_digit_limit: bool
) -> None:
    """Report an empty Decimal range whose bounds cannot be written (R10).

    The ``decimal`` module of CPython reads an int of any size. The one of
    PyPy writes the int as text first, so there ``decimal.Decimal(10**5000)``
    itself raises the ``ValueError`` about the limit, in 4.2.2 as well, and
    no range is ever compared. Without the limit the bounds are written in
    full (R3-06).
    """
    values: list[object] = _huge_arguments(arguments)
    # A Decimal writes its digits itself, without a limit.
    expected: str = (
        message.replace('F', _HUGE_FRACTION).replace('D', '1' + '0' * 5000)
        + ' empty'
        if int_digit_limit
        else _written_range(message, values)
    )
    readable: bool = True
    try:
        decimal.Decimal(10**5000)
    except ValueError:
        readable = False

    with pytest.raises(ValueError) as exc_info:
        _remap(*values)

    if readable:
        assert str(exc_info.value) == expected
    else:
        assert not str(exc_info.value).endswith(' empty')


def test_remap_empty_range_writes_every_int_it_can() -> None:
    """Keep the bounds in the message while CPython can write them (R10)."""
    with int_digits.int_digit_limit(0):
        with pytest.raises(ValueError) as exc_info:
            _remap(1.0, 10**5000, 10**5000, 0.0, 1.0)

        assert str(exc_info.value) == (
            f'Input range ({10**5000} to {10**5000}) is empty'
        )


def test_messages_with_a_value_beyond_the_int_digit_limit(
    int_digit_limit: bool,
) -> None:
    """Name the wrong argument when CPython cannot write it (R10, R3-06).

    An item of a list is labelled only when it fits the 200 characters of
    the label, which an int of 5001 digits never does (R9-ERROR-01).
    """
    huge: str = _HUGE if int_digit_limit else str(10**5000)
    listed: str = '[...]'
    to_int: typing.Any = converters.to_int
    with pytest.raises(TypeError) as exc_info:
        to_int('abc', regexp=10**5000)

    assert str(exc_info.value) == (
        f'unknown argument for regexp parameter: {huge}'
    )

    scale: typing.Any = converters.scale_1024
    with pytest.raises(TypeError) as exc_info:
        scale([10**5000], 3)

    assert str(exc_info.value) == f'x must be a number, got {listed}'


def _too_deep_to_show() -> list[object]:
    """Return a list nested too deeply for ``repr`` (CVF-R7-02).

    CPython 3.12 and later and PyPy write a list nested one level beyond
    the recursion limit, so the depth is far beyond it, where ``repr``
    raises ``RecursionError`` on every interpreter of the matrix.
    """
    nested: list[object] = []
    for _ in range(100_000):
        nested = [nested]

    return nested


class _Unshowable:
    """A value whose ``repr`` raises an error that is no ``ValueError``."""

    def __repr__(self) -> str:
        raise RuntimeError('no text for this value')


#: Values that ``repr`` cannot write, with the label of each: a list is
#: labelled two levels deep and an object by its type (R9-ERROR-01).
_CANNOT_SHOW: dict[str, tuple[typing.Callable[[], object], str]] = {
    'too deep': (_too_deep_to_show, '[[[...]]]'),
    'repr raises': (_Unshowable, '<_Unshowable object>'),
}


@pytest.mark.parametrize(
    ('make', 'shown'), list(_CANNOT_SHOW.values()), ids=list(_CANNOT_SHOW)
)
def test_messages_with_a_value_that_cannot_be_shown(
    make: typing.Callable[[], object], shown: str
) -> None:
    """Raise the intended error when a value has no text (CVF-R7-02).

    Writing the value for the message raised an error of its own, such as
    ``RecursionError``, which took the place of the error being reported.
    The value is labelled without its ``repr`` (R9-ERROR-01).
    """
    value: object = make()
    scale: typing.Any = converters.scale_1024
    to_int: typing.Any = converters.to_int
    calls: list[tuple[typing.Callable[[], object], str]] = [
        (lambda: scale(value, 3), 'x must be a number, got '),
        (lambda: scale(2**30, value), 'n_prefixes must be an integer, got '),
        (
            lambda: to_int('abc', regexp=value),
            'unknown argument for regexp parameter: ',
        ),
    ]
    call: typing.Callable[[], object]
    prefix: str
    for call, prefix in calls:
        with pytest.raises(TypeError) as exc_info:
            call()

        assert str(exc_info.value) == f'{prefix}{shown}'


class _BadInt(int):
    """An int whose own ``repr`` and ``bit_length`` raise."""

    def __repr__(self) -> str:
        raise ValueError('no repr')

    def bit_length(self) -> int:
        raise RuntimeError('no bit length')


def test_messages_with_an_int_whose_methods_raise() -> None:
    """Write an int subclass with the methods of ``int`` (CVF-R8-03).

    The message called the ``repr`` of the subclass and, when that raised
    ``ValueError``, its ``bit_length``, so the ``RuntimeError`` of the
    subclass took the place of the ``TypeError`` about the argument.
    """
    with pytest.raises(TypeError) as exc_info:
        _to_int('abc', regexp=_BadInt(1))

    assert str(exc_info.value) == 'unknown argument for regexp parameter: 1'


def test_remap_reads_new_max_before_new_min() -> None:
    """Keep the order in which 4.2.2 read its arguments.

    With two unusable arguments the first one that is read decides about
    the error, and on the Decimal path about the flags as well. 4.2.2 read
    ``new_max`` before ``new_min``.
    """
    with pytest.raises(TypeError):
        _remap(0.5, 0, 1, 'abc', None)

    with pytest.raises(ValueError):
        _remap(0.5, 0, 1, None, 'abc')

    half: decimal.Decimal = decimal.Decimal('0.5')
    with pytest.raises(ValueError, match=r'^new_max must be a number, got '):
        _remap(half, 0, 1, None, 'abc')

    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(TypeError):
            _remap(half, 0, 1, None, 0.5)

        assert context.flags[decimal.FloatOperation]

    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(TypeError):
            _remap(half, 0, 1, 0.5, None)

        assert not context.flags[decimal.FloatOperation]


def test_remap_nonfinite_value_keeps_errors_of_bounds() -> None:
    """Keep the 4.2.2 outcome of a nan or infinite value in every case."""
    with pytest.raises(OverflowError):
        converters.remap(math.inf, 0, 10**400, 0.0, 1.0)

    with pytest.raises(ValueError, match=r'^Input range \(.*\) is empty$'):
        converters.remap(math.inf, 2**53, 2**53 + 1, 0.0, 1.0)

    with pytest.raises(ValueError, match=r'^Output range \(.*\) is empty$'):
        converters.remap(math.nan, 0.0, 1.0, 2**53, 2**53 + 1)

    assert converters.remap(-math.inf, 0, 1, 0.0, 1.0) == -math.inf
    assert converters.remap(math.inf, 0, 1, 1.0, 0.0) == -math.inf


def test_remap_rounded_promotion_keeps_its_result() -> None:
    """Keep the 4.2.2 result when an int only loses bits as a float."""
    assert converters.remap(2**53 + 1, 0, 2**54, 0.0, 1.0) == (
        float(2**53 + 1) / float(2**54)
    )
    assert converters.remap(3, 0, 10**300, 0.0, 7.0) == (
        3.0 * 7.0 / float(10**300)
    )


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((0.0, -1e308, 1e308, 0.0, 1.0), 0.5),
        ((1e308, -1e308, 1e308, 0.0, 1.0), 1.0),
        ((1e308, -1e308, 0.0, 0.0, 1.0), 2.0),
        ((0.5, 0.0, 1.0, -1e308, 1e308), 0.0),
        ((0.25, 0.0, 1.0, -1e308, 1e308), -5e307),
        ((-1e308, 1e308, -1e308, 1e308, -1e308), -1e308),
    ],
    ids=[
        'input range',
        'input range and offset',
        'offset',
        'output range',
        'output range off centre',
        'both ranges',
    ],
)
def test_remap_wide_ranges(
    arguments: tuple[float, ...], expected: float
) -> None:
    """Remap exactly when an offset or range leaves the float range (C3)."""
    assert converters.remap(*arguments) == expected


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((1.5, 0.0, 1.0, -1.7e308, 0.0), 8.5e307),
        ((3.0, 0.0, 2.0, -1.5e308, 0.0), 7.5e307),
        ((1e308, 0.0, 0.5e308, -1.5e308, 0.0), 1.5e308),
        ((1.0, 0.0, 0.5, -1e308, 0.0), 1e308),
        ((-1.0, 0.0, 0.25, 1e308, 1.5e308), -1e308),
    ],
    ids=[
        'product',
        'product with a range of two',
        'product of large numbers',
        'quotient',
        'quotient with a negative value',
    ],
)
def test_remap_overflowing_intermediate(
    arguments: tuple[float, ...], expected: float
) -> None:
    """Add ``new_min`` before the result is rounded to a float (C4)."""
    assert converters.remap(*arguments) == expected


@pytest.mark.parametrize(
    ('arguments', 'expected'),
    [
        ((2.0, 0.0, 1.0, 1e308, 1.5e308), math.inf),
        ((2.0, 0.0, 1.0, -1e308, -1.5e308), -math.inf),
        ((1e308, 0.0, 0.5, 0.0, -2.0), -math.inf),
    ],
    ids=['sum', 'negative sum', 'negative product'],
)
def test_remap_final_overflow_is_infinity(
    arguments: tuple[float, ...], expected: float
) -> None:
    """Return infinity with its sign for a result beyond the floats."""
    assert converters.remap(*arguments) == expected


@pytest.mark.parametrize(
    'arguments',
    [
        (1e-160, 0.0, 1e-160, 0.0, 1e-160),
        (-1e-160, 0.0, 1e-160, 0.0, 1e-160),
        (1e-161, 0.0, 1e-161, 0.0, 1e-161),
        (3e-162, 0.0, 1e-162, 0.0, 1e-162),
        (2e-160, 1e-160, 3e-160, 4e-160, 8e-160),
        (2e-160, 3e-160, 1e-160, 8e-160, 4e-160),
        (1e-300, 0.0, 1e-290, 0.0, 1e-20),
        (
            2.8418319948287863e-184,
            0.0,
            1.6640883937092854e-131,
            0.0,
            8.700991275904306e-141,
        ),
    ],
)
def test_remap_subnormal_product(arguments: tuple[float, ...]) -> None:
    """Round once when the product is below the normal floats (C1)."""
    value, old_min, old_max, new_min, new_max = map(Fraction, arguments)
    expected: float = float(
        (value - old_min) * (new_max - new_min) / (old_max - old_min) + new_min
    )
    assert converters.remap(*arguments) == expected


def test_remap_subnormal_product_identity() -> None:
    """Map ``1e-160`` from a range back to itself (C1)."""
    assert converters.remap(1e-160, 0.0, 1e-160, 0.0, 1e-160) == 1e-160
    assert converters.remap(1e-300, 0.0, 1e-290, 0.0, 1e-20) == (
        9.999999999999999e-31
    )


def test_remap_smallest_normal_product_keeps_float_arithmetic() -> None:
    """Leave a product at the smallest normal float to float arithmetic."""
    smallest: float = sys.float_info.min
    assert converters.remap(smallest, 0.0, 1.0, 0.0, 1.0) == smallest
    assert converters.remap(smallest, 0.0, 3.0, 0.0, 1.0) == smallest / 3.0


def test_remap_decimal_intermediate_overflow() -> None:
    """Keep a result that fits when the product overflows (C5)."""
    large: decimal.Decimal = decimal.Decimal('1E+500000')
    with decimal.localcontext() as context:
        context.clear_flags()
        result = converters.remap(large, 0, large, 0, large)
        assert result == large
        assert type(result) is decimal.Decimal
        # The sum with ``new_min`` pads the coefficient to the precision,
        # exactly as it does one power of ten lower, without the overflow.
        assert result.as_tuple().exponent == 500000 - 27
        below = converters.remap(large / 10, 0, large / 10, 0, large / 10)
        assert below.as_tuple().exponent == 499999 - 27
        assert not context.flags[decimal.Overflow]
        assert not context.flags[decimal.Inexact]

        edge: decimal.Decimal = decimal.Decimal('9E+999999')
        half = converters.remap(decimal.Decimal('0.5'), -edge, edge, 0, 1)
        assert half == decimal.Decimal('0.5')
        assert not context.flags[decimal.Overflow]


def test_remap_decimal_intermediate_underflow() -> None:
    """Keep a result that fits when the product underflows (C5)."""
    tiny: decimal.Decimal = decimal.Decimal('1E-600000')
    with decimal.localcontext() as context:
        context.clear_flags()
        result = converters.remap(tiny, 0, tiny, 0, tiny)
        assert result == tiny
        assert result.as_tuple().exponent == -600000
        assert converters.remap(tiny, 0, tiny, tiny, 2 * tiny) == 2 * tiny
        assert not context.flags[decimal.Underflow]
        assert not context.flags[decimal.Subnormal]


#: The flags of an exact result in its normal range: none.
_NO_FLAGS: set[str] = set()


def _raised(context: decimal.Context) -> set[str]:
    """Name the flags that are set in ``context``."""
    return {
        signal.__name__ for signal, raised in context.flags.items() if raised
    }


@pytest.mark.parametrize(
    ('arguments', 'expected', 'flags'),
    [
        (
            (decimal.Decimal(1), 0, 689, 0, 1),
            '0.0015',
            {'Inexact', 'Rounded', 'Subnormal', 'Underflow'},
        ),
        (
            (decimal.Decimal(1), 0, 689, decimal.Decimal('0E-200'), 1),
            '0.0015',
            {'Inexact', 'Rounded', 'Subnormal', 'Underflow'},
        ),
        (
            (
                decimal.Decimal('0.0123'),
                0,
                decimal.Decimal('0.0456'),
                0,
                decimal.Decimal('0.0456'),
            ),
            '0.0123',
            _NO_FLAGS,
        ),
        (
            (
                decimal.Decimal('0.001'),
                0,
                decimal.Decimal('0.001'),
                0,
                decimal.Decimal('0.001'),
            ),
            '0.001',
            {'Subnormal'},
        ),
    ],
    ids=[
        'subnormal quotient',
        'subnormal quotient, padded zero',
        'tiny product',
        'subnormal result',
    ],
)
def test_remap_decimal_recovery_rounds_once(
    arguments: tuple[object, ...], expected: str, flags: set[str]
) -> None:
    """Round the exact result once in the caller's context (C5, R3-01).

    ``1 / 689`` is ``0.00145...``: a subnormal quotient that sets
    ``Underflow``. The quotient is the one rounding of 4.2.2, so its result
    stays, also when a zero with an exponent far below the others makes the
    exact numbers too long for the exact recovery (review CVF-01). Rounding
    it at the precision first gives the tie ``0.00145``, which a second
    rounding takes to ``0.0014``. The product
    ``0.0123 * 0.0456`` is subnormal and inexact here, which made 4.2.2
    return ``0.0132``. The square of the subnormal ``0.001`` lies below the
    smallest subnormal of this context, so 4.2.2 returned zero.
    """
    context: decimal.Context = decimal.Context(
        prec=3, Emin=-2, Emax=2, rounding=decimal.ROUND_HALF_EVEN
    )
    with decimal.localcontext(context) as caller:
        result: decimal.Decimal = _remap(*arguments)
        assert str(result) == expected
        assert _raised(caller) == flags


@pytest.mark.parametrize(
    'new_max',
    [decimal.Decimal(0), decimal.Decimal('0E-200')],
    ids=['zero', 'padded zero'],
)
def test_remap_decimal_underflow_of_the_quotient_keeps_4_2_2(
    new_max: decimal.Decimal,
) -> None:
    """Keep the 4.2.2 outcome of an underflow in the quotient (C5, CVF-01).

    The quotient ``0.0123 / -2`` is subnormal and rounds to ``-0.0062``,
    and adding ``new_min`` gives ``0.0061`` with ``Underflow``. Only the
    quotient and the sum underflow, which is the arithmetic of 4.2.2
    itself, so its value, flags and traps stay, although the exact result
    ``0.00615`` would round to ``0.0062``.
    """
    flags: set[str] = {'Inexact', 'Rounded', 'Subnormal', 'Underflow'}
    arguments: tuple[object, ...] = (
        decimal.Decimal(0),
        1,
        -1,
        decimal.Decimal('0.0123'),
        new_max,
    )
    with decimal.localcontext(_small_context()) as caller:
        caller.traps[decimal.Underflow] = False
        assert str(_remap(*arguments)) == '0.0061'
        assert _raised(caller) == flags

        for trap in (decimal.Underflow, decimal.Inexact):
            caller.clear_flags()
            caller.traps[trap] = True
            with pytest.raises(trap):
                _remap(*arguments)

            # The flags that come before a trapped signal differ between
            # the decimal modules of CPython and PyPy, so the arithmetic of
            # 4.2.2 on this interpreter is the reference.
            assert _raised(caller) == _flags_of_4_2_2(caller, arguments)
            caller.traps[trap] = False


def _flags_of_4_2_2(
    context: decimal.Context, arguments: tuple[object, ...]
) -> set[str]:
    """Name the flags that the arithmetic of 4.2.2 sets in ``context``.

    The arguments are converted with ``decimal.Decimal`` and every operation
    runs in a copy of ``context``, in the order of 4.2.2, until the end or
    until a trapped signal.
    """
    trial: decimal.Context = context.copy()
    trial.clear_flags()
    value, old_min, old_max, new_min, new_max = (
        decimal.Decimal(typing.cast('decimal.Decimal | int', argument))
        for argument in arguments
    )
    with contextlib.suppress(decimal.DecimalException):
        old_range: decimal.Decimal = trial.subtract(old_max, old_min)
        new_range: decimal.Decimal = trial.subtract(new_max, new_min)
        product: decimal.Decimal = trial.multiply(
            trial.subtract(value, old_min), new_range
        )
        trial.add(trial.divide(product, old_range), new_min)

    return _raised(trial)


@pytest.mark.parametrize(
    ('arguments', 'rounding', 'expected'),
    [
        (
            (_DECIMAL_TENTH, _DECIMAL_TENTH, -_DECIMAL_EDGE, 0, 1),
            decimal.ROUND_HALF_EVEN,
            '0',
        ),
        (
            (_DECIMAL_TENTH, _DECIMAL_TENTH, -_DECIMAL_EDGE, 0, 1),
            decimal.ROUND_FLOOR,
            '0',
        ),
        (
            (_DECIMAL_TENTH, 0, 2 * _DECIMAL_TENTH, -10, 10),
            decimal.ROUND_HALF_EVEN,
            '0',
        ),
        (
            (_DECIMAL_TENTH, 0, 2 * _DECIMAL_TENTH, -10, 10),
            decimal.ROUND_FLOOR,
            '-0',
        ),
    ],
    ids=[
        'zero offset',
        'zero offset, floor',
        'cancelling sum',
        'cancelling sum, floor',
    ],
)
def test_remap_decimal_recovery_keeps_the_sign_of_a_zero(
    arguments: tuple[object, ...], rounding: str, expected: str
) -> None:
    """Give a zero result the sign of the 4.2.2 arithmetic (C5, R3-01).

    4.2.2 divides and then adds ``new_min``, so a zero quotient takes the
    sign of the sum with ``new_min``. A zero offset over a negative input
    range is ``-0`` before that addition and ``0`` after it.
    """
    with decimal.localcontext(decimal.Context(rounding=rounding)):
        assert str(_remap(*arguments)) == expected


def test_remap_decimal_recovery_keeps_an_empty_range() -> None:
    """Find equal bounds after the other range overflowed (C5, R3-01).

    The trapped ``Overflow`` of the other range sends the call to the exact
    recovery, which finds the empty range. Only the caller's own flags of
    that recovery are set, so ``Overflow`` is not among them.
    """
    edge: decimal.Decimal = _DECIMAL_EDGE
    with decimal.localcontext(decimal.Context()) as context:
        with pytest.raises(
            ValueError, match=r'^Input range \(5 to 5\) is empty$'
        ):
            converters.remap(decimal.Decimal(1), 5, 5, -edge, edge)

        with pytest.raises(
            ValueError, match=r'^Output range \(5 to 5\) is empty$'
        ):
            converters.remap(decimal.Decimal(1), -edge, edge, 5, 5)

        assert _raised(context) == _NO_FLAGS

        # Without the trap the empty range is found in the arithmetic of
        # 4.2.2 itself, with the flag of the overflow.
        context.traps[decimal.Overflow] = False
        with pytest.raises(
            ValueError, match=r'^Input range \(5 to 5\) is empty$'
        ):
            converters.remap(decimal.Decimal(1), 5, 5, -edge, edge)

        assert context.flags[decimal.Overflow]


def _small_context(
    rounding: str = decimal.ROUND_HALF_EVEN,
) -> decimal.Context:
    """Give a context whose range a difference of 1800 already leaves."""
    return decimal.Context(prec=3, Emax=2, Emin=-2, rounding=rounding)


def test_remap_decimal_exact_recovery_finds_an_empty_range() -> None:
    """Find equal bounds in the exact recovery of a short call (C5, R3-02).

    The other range, ``1800``, overflows the context, so the exact recovery
    runs, and it finds the empty range itself.
    """
    big: decimal.Decimal = decimal.Decimal(900)
    with decimal.localcontext(_small_context()):
        with pytest.raises(
            ValueError, match=r'^Input range \(5 to 5\) is empty$'
        ):
            converters.remap(decimal.Decimal(1), 5, 5, -big, big)

        with pytest.raises(
            ValueError, match=r'^Output range \(5 to 5\) is empty$'
        ):
            converters.remap(decimal.Decimal(1), -big, big, 5, 5)


@pytest.mark.parametrize(
    ('arguments', 'rounding', 'expected'),
    [
        ((-900, -900, 900, 0, 1), decimal.ROUND_HALF_EVEN, '0'),
        ((0, -900, 900, -10, 10), decimal.ROUND_HALF_EVEN, '0'),
        ((0, -900, 900, -10, 10), decimal.ROUND_FLOOR, '-0'),
    ],
    ids=['zero offset', 'cancelling sum', 'cancelling sum, floor'],
)
def test_remap_decimal_exact_recovery_of_a_zero(
    arguments: tuple[int, ...], rounding: str, expected: str
) -> None:
    """Give a zero result of a short exact recovery its 4.2.2 sign (C5)."""
    value, *bounds = arguments
    with decimal.localcontext(_small_context(rounding)):
        result: decimal.Decimal = converters.remap(
            decimal.Decimal(value), *bounds
        )

    assert str(result) == expected


@pytest.mark.parametrize(
    'rounding',
    [decimal.ROUND_HALF_EVEN, decimal.ROUND_CEILING, decimal.ROUND_FLOOR],
)
@pytest.mark.parametrize('sign', [0, 1], ids=['zero', 'negative zero'])
def test_remap_decimal_wide_pass_keeps_the_sign_of_a_zero(
    sign: int, rounding: str
) -> None:
    """Keep the sign of a zero from the wide pass (C5, CVF-R6-02).

    ``1E+1000`` overflows the context and is too far from the zeros for the
    exact recovery, so the wide pass answers. Its zero has the sign of the
    4.2.2 arithmetic, which ``caller.plus`` would clear for ``-0`` in every
    rounding but ``ROUND_FLOOR``. That is the sign that the exact recovery
    gives to the same call with ``1E+10``, which is near enough for it:
    ``-0`` for a negative zero, and with ``ROUND_FLOOR`` also for a zero,
    because ``0 - 0`` is ``-0`` there.
    """
    zero: decimal.Decimal = decimal.Decimal((sign, (0,), 0))
    with decimal.localcontext(_small_context(rounding)) as context:
        result: decimal.Decimal = converters.remap(
            zero, 0, decimal.Decimal('1E+1000'), zero, 1
        )
        flags: set[str] = _raised(context)
        exact: decimal.Decimal = converters.remap(
            zero, 0, decimal.Decimal('1E+10'), zero, 1
        )

    negative: bool = bool(sign) or rounding == decimal.ROUND_FLOOR
    assert result.is_zero()
    assert result.is_signed() == negative
    assert exact.is_zero()
    assert exact.is_signed() == negative
    # The exponent of the zero is clamped, as for any other operation.
    assert flags == {'Clamped', 'Rounded'}


def test_remap_decimal_exact_recovery_beyond_the_widest_range() -> None:
    """Leave an exact product beyond ``MAX_EMAX`` to the wide pass (C5).

    The numbers are short, so the exact recovery runs, but the product of
    two of them has an exponent beyond the widest range that ``decimal``
    has. The wide pass then overflows the same way. The exponent is taken
    from ``decimal.MAX_EMAX``, so every number exists on a 32-bit build as
    well (review CVF-06).
    """
    # The zeros carry the same exponent, so the numbers stay short.
    exponent: int = decimal.MAX_EMAX - 10
    high: decimal.Decimal = decimal.Decimal((0, (2,), exponent))
    value: decimal.Decimal = decimal.Decimal((0, (1,), exponent))
    zero: decimal.Decimal = decimal.Decimal((0, (0,), exponent))
    with (
        decimal.localcontext(_small_context()),
        pytest.raises(decimal.Overflow),
    ):
        converters.remap(value, zero, high, zero, high)


@pytest.mark.parametrize(
    'exponent',
    [decimal.MAX_EMAX // 2, decimal.MIN_EMIN // 2],
    ids=['far above', 'far below'],
)
def test_remap_decimal_exact_recovery_is_bounded(exponent: int) -> None:
    """Skip the exact recovery for numbers whose span is too long (C5).

    The exact recovery may use four digits per digit of the precision plus
    100. A bound half the widest exponent away from the other numbers would
    need hundreds of millions of digits, so the wide pass answers instead,
    and quickly. The exponents are taken from ``decimal.MAX_EMAX`` and
    ``decimal.MIN_EMIN``, so the bounds exist on a 32-bit build as well
    (review CVF-06).
    """
    # Built from text: a unary minus in the context would round it.
    far: decimal.Decimal = decimal.Decimal(f'1E{exponent:+d}')
    near: decimal.Decimal = decimal.Decimal(f'-1E{exponent:+d}')
    started: float = time.perf_counter()
    with decimal.localcontext(_small_context()) as context:
        context.traps[decimal.Overflow] = False
        context.traps[decimal.Underflow] = False
        context.traps[decimal.InvalidOperation] = False
        converters.remap(decimal.Decimal(1), near, far, 0, 1)

    assert time.perf_counter() - started < 5


def test_remap_decimal_wide_pass_keeps_the_inexact_trap() -> None:
    """Raise ``Inexact`` for a rounded wide pass when it is trapped (C5).

    Beyond the digit bound the wide pass rounds every operation. With
    ``Inexact`` trapped such a rounding raises, as it does for any decimal
    operation, because a rounded term can change the result completely:
    here the offset loses the 1 and the result would be a zero for a true
    1. Review round 7 asked for an untrapped pass, which returned that
    zero silently.
    """
    edge: decimal.Decimal = decimal.Decimal('9E+999999')
    context: decimal.Context = decimal.Context(
        traps=[decimal.Inexact, decimal.Overflow]
    )
    with (
        decimal.localcontext(context),
        pytest.raises(decimal.Inexact),
    ):
        converters.remap(decimal.Decimal(1), -edge, edge, -edge, edge)

    small: decimal.Context = _small_context()
    small.traps[decimal.Inexact] = True
    value: decimal.Decimal = decimal.Decimal('1.234E+1000')
    with decimal.localcontext(small), pytest.raises(decimal.Inexact):
        converters.remap(value, 0, value, 0, 1)


def test_remap_decimal_final_value_is_judged_by_the_caller() -> None:
    """Signal a result that does not fit in the caller's context (C5)."""
    huge: decimal.Decimal = decimal.Decimal('1E+999999')
    tiny: decimal.Decimal = decimal.Decimal('1E-999999')
    with decimal.localcontext() as context:
        with pytest.raises(decimal.Overflow):
            converters.remap(huge, 0, 1, 0, 10)

        context.traps[decimal.Overflow] = False
        context.clear_flags()
        assert converters.remap(huge, 0, 1, 0, 10) == decimal.Decimal(
            'Infinity'
        )
        assert context.flags[decimal.Overflow]

        context.clear_flags()
        assert converters.remap(tiny, 0, 1, 0, tiny) == 0
        assert context.flags[decimal.Underflow]

        context.traps[decimal.Underflow] = True
        with pytest.raises(decimal.Underflow):
            converters.remap(tiny, 0, 1, 0, tiny)


def test_remap_decimal_ordinary_route_flags_and_traps() -> None:
    """Show the caller the flags and traps of 4.2.2 without overflow (C5)."""
    one: decimal.Decimal = decimal.Decimal(1)
    with decimal.localcontext() as context:
        context.clear_flags()
        exact = converters.remap(decimal.Decimal('250.0'), 0, 1000, 0, 100)
        assert str(exact) == '25.0'
        assert not context.flags[decimal.Inexact]
        assert not context.flags[decimal.Rounded]

        third = converters.remap(one, 0, 3, 0, 1)
        assert str(third) == '0.3333333333333333333333333333'
        assert context.flags[decimal.Inexact]
        assert context.flags[decimal.Rounded]
        assert not context.flags[decimal.Overflow]

        context.clear_flags()
        with pytest.raises(decimal.InvalidOperation):
            converters.remap(decimal.Decimal('sNaN'), 0, 1, 0, 1)
        assert context.flags[decimal.InvalidOperation]

        context.traps[decimal.Inexact] = True
        with pytest.raises(decimal.Inexact):
            converters.remap(one, 0, 3, 0, 1)

        assert (
            str(converters.remap(decimal.Decimal('250.0'), 0, 1000, 0, 100))
            == '25.0'
        )


def test_remap_decimal_wide_route_flags_and_traps() -> None:
    """Apply the caller's traps and flags after an overflow as well (C5)."""
    large: decimal.Decimal = decimal.Decimal('1E+500000')
    with decimal.localcontext() as context:
        context.clear_flags()
        third = converters.remap(large, 0, 3 * large, 0, 1)
        assert str(third) == '0.3333333333333333333333333333'
        assert context.flags[decimal.Inexact]
        assert context.flags[decimal.Rounded]
        assert not context.flags[decimal.Overflow]

        context.traps[decimal.Inexact] = True
        context.clear_flags()
        assert converters.remap(large, 0, large, 0, large) == large
        assert not context.flags[decimal.Inexact]

        with pytest.raises(decimal.Inexact):
            converters.remap(large, 0, 3 * large, 0, 1)
        assert context.flags[decimal.Inexact]
        assert not context.flags[decimal.Overflow]


def test_remap_decimal_intermediate_beyond_the_widest_overflows() -> None:
    """Pin the limit of the wide exponent range for a product (C5, B7, R4).

    The square of the largest power of ten of this context has no exponent
    in any decimal context, so the signal of 4.2.2 stays.
    """
    with decimal.localcontext() as context:
        context.Emax = decimal.MAX_EMAX // 2 + 1
        context.clear_flags()
        large: decimal.Decimal = decimal.Decimal((0, (1,), context.Emax))
        with pytest.raises(decimal.Overflow):
            converters.remap(large, 0, large, 0, large)

        assert context.flags[decimal.Overflow]

        context.traps[decimal.Overflow] = False
        context.clear_flags()
        assert converters.remap(large, 0, large, 0, large) == decimal.Decimal(
            'Infinity'
        )
        assert context.flags[decimal.Overflow]

    # One power of ten lower the square fits the widest range.
    with decimal.localcontext() as context:
        context.Emax = decimal.MAX_EMAX // 2
        fitting: decimal.Decimal = decimal.Decimal((0, (1,), context.Emax))
        assert converters.remap(fitting, 0, fitting, 0, fitting) == fitting


def test_remap_decimal_intermediate_beyond_the_widest_underflows() -> None:
    """Pin the limit of the wide exponent range for a tiny product (R4)."""
    with decimal.localcontext() as context:
        context.Emin = decimal.MIN_EMIN
        # The square lies below the smallest subnormal of the widest range.
        exponent: int = decimal.MIN_EMIN // 2 - context.prec - 2
        assert 2 * exponent < context.Etiny()
        tiny: decimal.Decimal = decimal.Decimal((0, (1,), exponent))

        context.clear_flags()
        result: decimal.Decimal = converters.remap(tiny, 0, tiny, 0, tiny)
        assert result.is_zero()
        assert context.flags[decimal.Underflow]

        context.traps[decimal.Underflow] = True
        context.clear_flags()
        with pytest.raises(decimal.Underflow):
            converters.remap(tiny, 0, tiny, 0, tiny)

        assert context.flags[decimal.Underflow]


def _decimal_of(
    sign: int, digits: tuple[int, ...], exponent: int
) -> decimal.Decimal:
    """Build a Decimal from its parts, without a context that rounds it."""
    return decimal.Decimal((sign, digits, exponent))


def test_remap_decimal_exact_recovery_auxiliary_product_overflows() -> None:
    """Round once when only ``new_min * old_range`` overflows (C5, CVF-R5-01).

    The exact recovery adds ``new_min * old_range`` to the product of the
    offset and the new range. That auxiliary product, ``9 * 10**(2 * E)``, is
    no term of the 4.2.2 arithmetic and lies beyond the widest exponent
    range, while the product of the formula, ``-0.09495 * 10**(2 * E)``,
    fits. The exact result ``8.90505 * 10**E`` rounds once to ``8.91``.
    Rounding every step gives ``8.90``. The exponent is taken from
    ``decimal.MAX_EMAX``, so the numbers exist on a 32-bit build as well.
    """
    exponent: int = decimal.MAX_EMAX // 2 + 1
    zero: decimal.Decimal = _decimal_of(0, (0,), exponent)
    one: decimal.Decimal = _decimal_of(0, (1,), exponent)
    value: decimal.Decimal = _decimal_of(0, (1, 8, 9, 9), exponent - 5)
    low: decimal.Decimal = _decimal_of(0, (9,), exponent)
    high: decimal.Decimal = _decimal_of(0, (4,), exponent)
    with decimal.localcontext(
        decimal.Context(
            prec=3, Emax=exponent, rounding=decimal.ROUND_HALF_EVEN
        )
    ) as context:
        result: decimal.Decimal = converters.remap(value, zero, one, low, high)
        assert result.as_tuple() == (0, (8, 9, 1), exponent - 2)
        assert _raised(context) == {'Inexact', 'Rounded'}

        # A product of the formula itself beyond the widest range keeps the
        # signal of 4.2.2 (B7).
        with pytest.raises(decimal.Overflow):
            converters.remap(one, zero, one, zero, one)


def test_remap_decimal_exact_recovery_auxiliary_product_underflows() -> None:
    """Round once when only ``new_min * old_range`` underflows (CVF-R5-01).

    The mirror image of the overflow: ``9 * 10**(2 * G)`` lies below the
    widest exponent range, while the product of the formula,
    ``-947.5 * 10**(2 * G)``, fits. The exact result ``-938.5 * 10**G``
    rounds once to ``-938``. Rounding every step gives ``-941``.
    """
    exponent: int = (decimal.MIN_EMIN - 1) // 2
    zero: decimal.Decimal = _decimal_of(0, (0,), exponent)
    one: decimal.Decimal = _decimal_of(0, (1,), exponent)
    value: decimal.Decimal = _decimal_of(0, (1, 8, 9, 5), exponent - 1)
    low: decimal.Decimal = _decimal_of(0, (9,), exponent)
    high: decimal.Decimal = _decimal_of(0, (4,), exponent)
    with decimal.localcontext(
        decimal.Context(
            prec=3, Emin=exponent, rounding=decimal.ROUND_HALF_EVEN
        )
    ) as context:
        result: decimal.Decimal = converters.remap(value, zero, one, low, high)
        assert result.as_tuple() == (1, (9, 3, 8), exponent)
        assert _raised(context) == {'Inexact', 'Rounded'}


def test_remap_decimal_untrapped_overflow() -> None:
    """Follow the flags when an untrapped overflow ends differently (C5)."""
    large: decimal.Decimal = decimal.Decimal('1E+500000')
    edge: decimal.Decimal = decimal.Decimal('9E+999999')
    with decimal.localcontext() as context:
        context.traps[decimal.Overflow] = False
        context.clear_flags()
        # 4.2.2 returned Infinity here.
        assert converters.remap(large, 0, large, 0, large) == large
        # 4.2.2 divided infinity by infinity here, an InvalidOperation.
        assert converters.remap(edge, -edge, edge, 0, 1) == 1
        assert not context.flags[decimal.Overflow]
        assert not context.flags[decimal.InvalidOperation]


def test_remap_decimal_bounds_that_differ_below_the_exponent_range() -> None:
    """Never call two different Decimal bounds an empty range (C5)."""
    low: decimal.Decimal = decimal.Decimal('1E-999999')
    high: decimal.Decimal = decimal.Decimal(
        '1.00000000000000000000000000000000001E-999999'
    )
    assert high - low == 0
    assert converters.remap(high, low, high, 0, 1) == 1
    # The result is rounded to the 28 digits of the context, which drops
    # the digits that made the bounds differ.
    assert converters.remap(decimal.Decimal(1), 0, 1, low, high) == low


@pytest.mark.parametrize(
    ('precision', 'arguments', 'message'),
    [
        (
            3,
            (decimal.Decimal(1), 0, 0, 0, decimal.Decimal('1.234')),
            'Input range (0 to 0) is empty',
        ),
        (
            28,
            (0, 0, 0, decimal.Decimal(1), 10**400),
            'Input range (0 to 0) is empty',
        ),
        (
            3,
            (decimal.Decimal(1), 0, decimal.Decimal('1.234'), 5, 5),
            'Output range (5 to 5) is empty',
        ),
    ],
    ids=['input, prec 3', 'input, int bound', 'output, prec 3'],
)
def test_remap_decimal_subtracts_both_ranges_before_the_empty_check(
    precision: int, arguments: tuple[object, ...], message: str
) -> None:
    """Keep the order of 4.2.2: both subtractions, then the check (R3-02).

    The other subtraction rounds, so it sets ``Inexact`` and ``Rounded``
    before the empty range is found, and a trapped ``Inexact`` wins.
    """
    with decimal.localcontext(decimal.Context(prec=precision)) as context:
        with pytest.raises(ValueError) as exc_info:
            _remap(*arguments)

        assert str(exc_info.value) == message
        assert context.flags[decimal.Inexact]
        assert context.flags[decimal.Rounded]

        context.clear_flags()
        context.traps[decimal.Inexact] = True
        with pytest.raises(decimal.Inexact):
            _remap(*arguments)

        assert context.flags[decimal.Inexact]


def test_remap_decimal_bounds_equal_as_decimals() -> None:
    """Compare a Fraction bound as the Decimal that the arithmetic uses."""
    with pytest.raises(ValueError, match=r'^Input range \(1/2 to 0.5\) is'):
        _remap(
            decimal.Decimal(1), Fraction(1, 2), decimal.Decimal('0.5'), 0, 1
        )

    third: decimal.Decimal = decimal.Decimal(1) / decimal.Decimal(3)
    with pytest.raises(ValueError, match=r'^Output range \(.*\) is empty$'):
        _remap(decimal.Decimal(1), 0, 1, third, Fraction(1, 3))

    # The conversion of the Fraction rounds before any range is compared,
    # as every operation of 4.2.2 did, so a trapped ``Inexact`` wins (R3-02).
    with decimal.localcontext() as context:
        context.traps[decimal.Inexact] = True
        with pytest.raises(decimal.Inexact):
            _remap(decimal.Decimal(1), 0, 1, third, Fraction(1, 3))


class _ReadOnce(Fraction):
    """A Fraction that records every read of its value by the library."""

    reads: typing.ClassVar[list[str]] = []

    def _read(self, name: str) -> None:
        type(self).reads.append(f'{Fraction.__str__(self)} {name}')

    @property
    def numerator(self) -> int:
        self._read('numerator')
        return super().numerator

    @property
    def denominator(self) -> int:
        self._read('denominator')
        return super().denominator

    def __float__(self) -> float:
        self._read('__float__')
        return super().__float__()

    def __eq__(self, b: object) -> bool:
        self._read('__eq__')
        return super().__eq__(b)

    def __ne__(self, b: object) -> bool:
        self._read('__ne__')
        return super().__ne__(b)


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (0.5, 50.0),
        (decimal.Decimal('0.5'), decimal.Decimal('50.0')),
        (Fraction(1, 2), 50.0),
    ],
    ids=['float path', 'Decimal path', 'Fraction value'],
)
def test_remap_reads_a_fraction_bound_once(
    value: object, expected: object
) -> None:
    """Read every part of a Fraction bound at most once (CVF-R9-1, R2).

    The bounds were compared with the caller's ``__eq__`` and converted
    with its ``__float__`` or its ``numerator`` again afterwards, so a
    subclass could answer the two reads differently.
    """
    _ReadOnce.reads.clear()
    low: _ReadOnce = _ReadOnce(1, 4)
    high: _ReadOnce = _ReadOnce(3, 4)
    assert _remap(value, low, high, -50, 150) == expected
    for read in _ReadOnce.reads:
        assert _ReadOnce.reads.count(read) == 1, _ReadOnce.reads


def test_remap_compares_fraction_bounds_as_numbers() -> None:
    """Compare Fraction bounds by value, not with their ``__eq__`` (CVF-R9-1).

    4.2.2 compared the floats of the bounds, so a subclass with an
    ``__eq__`` of its own still gave a range.
    """

    class Equal(Fraction):
        def __eq__(self, b: object) -> bool:
            return True

    assert _remap(0.5, Equal(0), Equal(1), 0, 100) == 50.0
    assert _remap(decimal.Decimal('0.5'), Equal(0), Equal(1), 0, 100) == (
        decimal.Decimal('50.0')
    )


class _NanSaying(decimal.Decimal):
    """A Decimal that calls itself nan whatever its value."""

    def is_nan(self) -> bool:
        return True


def test_scale_1024_reads_a_decimal_subclass_once() -> None:
    """Test a Decimal subclass for nan on its snapshot (CVF-R9-2, R2).

    ``scale_1024`` asked the caller's ``is_nan`` and converted the number
    with ``float()`` afterwards, two reads that can disagree. 4.2.2 never
    asked ``is_nan`` and scaled the number.
    """
    assert _scale_1024(_NanSaying('2048'), 3) == (2.0, 1)
    with pytest.raises(ValueError, match=r'^cannot scale nan$'):
        _scale_1024(_NanSaying('NaN'), 3)


def _outcome(call: typing.Callable[[], object]) -> object:
    """Return the result of ``call``, or the type and text of its error."""
    try:
        return call()
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        return type(error), str(error)


def _checked_twin(number: object) -> object:
    """Return a subclass instance equal to ``number``, or ``number`` itself.

    A subclass of ``int`` or ``float`` skips the quick paths of ``remap``
    and ``scale_1024``, so its outcome is that of the checked path.
    """
    if type(number) is float:
        return _Float(number)
    elif type(number) is int:
        return _Int(number)
    return number


_BIG: int = 2**53

#: Arguments of ``remap`` that the quick float path sees: ordinary calls,
#: infinities, nan, empty ranges, ints that a float cannot hold exactly or
#: at all, and results that leave the float range.
_PLAIN_REMAPS: list[tuple[object, ...]] = [
    (0.5, 0.0, 1.0, 0, 100),
    (37.5, 0, 100, 0, 80),
    (46.0, 0.0, 100.0, -80.0, 10.0),
    (-0.0, 0.0, 1.0, 0.0, 1.0),
    (1.5, 1.0, 1.0, 0, 1),
    (1.5, 0, 1, 2.0, 2.0),
    (math.inf, 0.0, 1.0, 0, 1),
    (math.nan, 0.0, 1.0, 0, 1),
    (0.5, math.inf, 1.0, 0, 1),
    (0.5, 0.0, 1.0, -math.inf, 1),
    (0.5, 0.0, math.nan, 0, 1),
    (1.0, _BIG, _BIG + 1, 0.0, 1.0),
    (float(_BIG), _BIG, _BIG + 2, 0, 1.0),
    (0.5, 0, 10**400, 0, 1.0),
    (1e300, 0.0, 1e-300, 0.0, 1e300),
    (1e-300, 0.0, 1e300, 0.0, 1e-300),
    (True, 0.0, 2, 0, 1),
]


@pytest.mark.parametrize('arguments', _PLAIN_REMAPS, ids=repr)
def test_remap_quick_float_path_matches_the_checked_path(
    arguments: tuple[object, ...],
) -> None:
    """Give plain ints and floats the outcome of the checked float path.

    The quick path of ``remap`` is an optimisation only, so its result and
    its errors are those of the same numbers as subclasses.
    """
    twins: tuple[object, ...] = tuple(map(_checked_twin, arguments))
    quick: object = _outcome(lambda: _remap(*arguments))
    checked: object = _outcome(lambda: _remap(*twins))
    if isinstance(quick, float) and math.isnan(quick):
        assert isinstance(checked, float)
        assert math.isnan(checked)
    else:
        assert repr(quick) == repr(checked)


@pytest.mark.parametrize(
    ('x', 'n_prefixes'),
    [
        (0, 9),
        (0.0, 9),
        (-0.0, 9),
        (512, 9),
        (1024, 9),
        (2**30 - 1, 9),
        (2**60, 3),
        (123456.789, 9),
        (1e-300, 9),
        (2**2000, 9),
        (-2048, 9),
        (-1.5, 9),
        (math.inf, 9),
        (-math.inf, 9),
        (math.nan, 9),
        (1024, 0),
    ],
    ids=repr,
)
def test_scale_1024_quick_path_matches_the_checked_path(
    x: float, n_prefixes: int
) -> None:
    """Give plain ints and floats the outcome of the checked path.

    The quick path of ``scale_1024`` is an optimisation only, so its result
    and its errors are those of the same number as a subclass.
    """
    quick: object = _outcome(lambda: _scale_1024(x, n_prefixes))
    checked: object = _outcome(
        lambda: _scale_1024(_checked_twin(x), n_prefixes)
    )
    assert repr(quick) == repr(checked)


class _UnhashableMeta(type):
    """A metaclass with ``__eq__``, which makes its classes unhashable."""

    def __eq__(cls, other: object) -> bool:
        return cls is other


class _OfUnhashableType(metaclass=_UnhashableMeta):
    """An object whose type cannot be hashed."""

    def __str__(self) -> str:
        return 'spam'

    def __float__(self) -> float:
        return 0.5


def test_converters_accept_an_object_of_an_unhashable_type() -> None:
    """Test the type of the input by identity, never by hash (CVF-R9-3).

    The quick paths looked the type of the input up in a set, which hashes
    the type, and a metaclass with ``__eq__`` of its own makes that raise
    ``TypeError``. 4.2.2 wrote such an object with ``str()`` and kept it as
    a value in ``apply_recursive``.
    """
    spam: typing.Any = _OfUnhashableType()
    assert converters.to_unicode(spam) == 'spam'
    assert converters.to_str(spam) == b'spam'
    assert formatters.apply_recursive(
        formatters.camel_to_underscore, {'aB': spam}
    ) == {'a_b': spam}
    assert formatters.apply_recursive(
        formatters.camel_to_underscore, {'aB': [spam]}
    ) == {'a_b': [spam]}


class _UnhashableABCMeta(abc.ABCMeta):
    """An ``abc.ABCMeta`` with ``__eq__``, so its classes are unhashable."""

    def __eq__(cls, other: object) -> bool:
        return cls is other


class _UnhashableInt(int, metaclass=_UnhashableMeta):
    """An int, a ``numbers.Integral`` only through ``int``."""


class _UnhashableFloat(float, metaclass=_UnhashableMeta):
    """A float, a ``numbers.Real`` only through ``float``."""


class _UnhashableFraction(Fraction, metaclass=_UnhashableABCMeta):
    """A Fraction whose class cannot be hashed."""


class _UnhashableNumber(metaclass=_UnhashableMeta):
    """A number of no abstract number class, with an unhashable class."""

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __float__(self) -> float:
        return float(self.value)

    def __int__(self) -> int:
        return self.value

    def __index__(self) -> int:
        return self.value


@pytest.mark.parametrize(
    ('call', 'expected'),
    [
        pytest.param(
            lambda: _remap(_UnhashableInt(5), 0, 10, 0, 100),
            50,
            id='remap int subclass',
        ),
        pytest.param(
            lambda: _remap(_UnhashableInt(5), 0.0, 10, 0, 100),
            50.0,
            id='remap int subclass, float bound',
        ),
        pytest.param(
            lambda: _remap(_UnhashableFloat(0.5), 0, 1, 0, 100),
            50.0,
            id='remap float subclass',
        ),
        pytest.param(
            lambda: _remap(_UnhashableFraction(1, 2), 0, 1, 0, 100),
            50.0,
            id='remap Fraction subclass',
        ),
        pytest.param(
            lambda: _remap(0.5, 0, _UnhashableFraction(1), 0, 100),
            50.0,
            id='remap Fraction subclass bound',
        ),
        pytest.param(
            lambda: _remap(_UnhashableNumber(5), 0, 10, 0, 100),
            50,
            id='remap other number',
        ),
        pytest.param(
            lambda: _scale_1024(_UnhashableInt(2048), 9),
            (2.0, 1),
            id='scale_1024 int subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_UnhashableFloat(2048.0), 9),
            (2.0, 1),
            id='scale_1024 float subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_UnhashableFraction(2048), 9),
            (2.0, 1),
            id='scale_1024 Fraction subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_UnhashableNumber(2048), 9),
            (2.0, 1),
            id='scale_1024 other number',
        ),
    ],
)
def test_numbers_of_an_unhashable_class(
    call: typing.Callable[[], object], expected: object
) -> None:
    """Test numbers against abstract classes without hashing (CVF-R9-4).

    ``isinstance`` against ``numbers.Integral``, ``numbers.Real`` or
    ``fractions.Fraction`` hashes the class of the value, which raises for
    a class whose metaclass has an ``__eq__`` of its own. 4.2.2 did not test
    against these classes and gave these results, except that it sent a
    Fraction to the int path (C2).
    """
    result: object = call()
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    ('regexp', 'expected'),
    [
        pytest.param(r'(\d*)', 5, id='empty group'),
        pytest.param(r'x?', 5, id='empty match without groups'),
        pytest.param(r'(x)?', 5, id='group that took no part'),
    ],
)
def test_to_int_empty_text_that_the_pattern_matches(
    regexp: str, expected: int
) -> None:
    """Test a pattern that matches empty text.

    The match of empty text is empty, which ``int()`` rejects, so the
    default comes back, as in 4.2.2, which did not search empty text.
    """
    assert converters.to_int('', 5, regexp=regexp) == expected


class _NoDecimal:
    """A number that ``Decimal()`` does not take, which records its repr."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __float__(self) -> float:
        return 5.0

    def __repr__(self) -> str:
        self.calls.append('repr')
        return '<spam>'


@pytest.mark.parametrize('position', [0, 1, 2, 3, 4])
def test_remap_decimal_refuses_a_type_without_running_its_code(
    position: int,
) -> None:
    """Test the error for an argument that ``Decimal()`` does not accept.

    The pure Python ``decimal`` of PyPy writes the ``repr`` of the argument
    into its error, which runs the caller's code on an error path (R1). The
    type is checked before ``Decimal()`` is called, and the message is the
    one of CPython (review CVF-R9-5).
    """
    spam: _NoDecimal = _NoDecimal()
    arguments: list[object] = [decimal.Decimal(5), 0, 10, 0, 100]
    if position == 0:
        arguments[1] = decimal.Decimal(0)
    arguments[position] = spam
    with pytest.raises(
        TypeError,
        match=r'^conversion from _NoDecimal to Decimal is not supported$',
    ):
        _remap(*arguments)
    assert spam.calls == []


#: What the caller's code of ``_SPY`` was asked, in order.
_SPY_HOOKS: list[str] = []


class _RecordingMeta(type):
    """A metaclass that records every attribute its classes lack."""

    def __getattr__(cls, name: str) -> object:
        _SPY_HOOKS.append(f'metaclass {name}')
        raise AttributeError(name)


def _spy_class(value: object) -> type:
    """Record a request for the ``__class__`` of a spy."""
    _SPY_HOOKS.append('__class__')
    return type(value)


#: An object that records when it is asked for its ``__class__``, and whose
#: metaclass records every attribute its class lacks. The class is built at
#: run time, because a ``__class__`` property in a class body is refused by
#: the type checkers.
_SPY: typing.Any = _RecordingMeta(
    '_Spy', (), {'__class__': property(_spy_class)}
)()


@pytest.mark.parametrize(
    ('call', 'error'),
    [
        pytest.param(
            lambda: converters.to_int('5', regexp=_SPY),
            'unknown argument for regexp parameter: <_Spy object>',
            id='to_int regexp',
        ),
        pytest.param(
            lambda: converters.to_float('5', regexp=_SPY),
            'unknown argument for regexp parameter',
            id='to_float regexp',
        ),
        pytest.param(
            lambda: _scale_1024(_SPY, 3),
            'x must be a number, got <_Spy object>',
            id='scale_1024',
        ),
        pytest.param(
            lambda: _remap(_SPY, 0, 1, 0, 1),
            None,
            id='remap int path',
        ),
        pytest.param(
            lambda: _remap(0.5, 0, _SPY, 0, 1),
            None,
            id='remap float path',
        ),
        pytest.param(
            lambda: _remap(_SPY, decimal.Decimal(0), 1, 0, 1),
            'conversion from _Spy to Decimal is not supported',
            id='remap Decimal path',
        ),
        pytest.param(
            lambda: formatters.camel_to_underscore(_SPY),
            'expected str, got _Spy',
            id='camel_to_underscore',
        ),
    ],
)
def test_argument_checks_run_no_caller_code(
    call: typing.Callable[[], object], error: str | None
) -> None:
    """Test the type of an argument without its ``__class__`` (R9-ERROR-03).

    ``isinstance`` asks the value for its ``__class__``, and ``hasattr`` on
    its class runs the ``__getattr__`` of the metaclass. The checks that
    end in an error read the type and the namespaces of its classes only.
    The errors of ``int()`` and ``float()`` keep their own text.
    """
    _SPY_HOOKS.clear()
    with pytest.raises(TypeError) as exc_info:
        call()
    if error is not None:
        assert str(exc_info.value) == error
    assert _SPY_HOOKS == []


#: The hooks of the lying subclasses below that were called, in order.
_LIES: list[str] = []


class _LyingInt(int):
    """An int whose conversions all lie and are recorded."""

    def __int__(self) -> int:
        _LIES.append('__int__')
        return 8

    def __index__(self) -> int:
        _LIES.append('__index__')
        return 7

    def __abs__(self) -> int:
        _LIES.append('__abs__')
        return 9

    def __str__(self) -> str:
        _LIES.append('__str__')
        return '6'


class _LyingFloat(float):
    """A float whose conversions lie and are recorded."""

    def __float__(self) -> float:
        _LIES.append('__float__')
        return 1e300

    def __repr__(self) -> str:
        _LIES.append('__repr__')
        return '6.0'


class _LyingText(str):
    """Text whose length and conversion lie and are recorded."""

    def __len__(self) -> int:
        _LIES.append('__len__')
        return 0

    def __str__(self) -> str:
        _LIES.append('__str__')
        return '6'


@pytest.mark.parametrize(
    'bound',
    [
        pytest.param(_LyingInt(10), id='int subclass'),
        pytest.param(_LyingFloat(10.0), id='float subclass'),
        pytest.param(_LyingText('10'), id='str subclass'),
    ],
)
def test_remap_decimal_reads_a_subclass_by_its_value(bound: object) -> None:
    """Read an int, float or str subclass by the value it holds (CVF-R9-6).

    The C ``decimal`` reads the stored value. The pure Python ``decimal`` of
    PyPy asks the value for its ``__int__``, ``__float__`` or ``__len__``, so
    the result depended on the interpreter. The value is copied into the
    builtin type without its hooks first.
    """
    _LIES.clear()
    assert _remap(decimal.Decimal(5), 0, bound, 0, 100) == decimal.Decimal(50)
    assert _remap(bound, decimal.Decimal(0), 20, 0, 100) == decimal.Decimal(50)
    assert _LIES == []


class _LyingTuple(tuple[object, ...]):
    """A tuple whose sequence methods lie and are recorded."""

    def __len__(self) -> int:
        _LIES.append('__len__')
        return 3

    def __getitem__(self, index: typing.Any) -> typing.Any:
        _LIES.append('__getitem__')
        lie: typing.Any = (1, (9, 9), 0)
        return lie[index]

    def __iter__(self) -> typing.Iterator[object]:
        _LIES.append('__iter__')
        return iter((1, (9, 9), 0))


class _LyingList(list[object]):
    """A list whose sequence methods lie and are recorded."""

    def __len__(self) -> int:
        _LIES.append('__len__')
        return 3

    def __getitem__(self, index: typing.Any) -> typing.Any:
        _LIES.append('__getitem__')
        lie: list[object] = [1, [9, 9], 0]
        return lie[index]

    def __iter__(self) -> typing.Iterator[object]:
        _LIES.append('__iter__')
        return iter([1, [9, 9], 0])


@pytest.mark.parametrize(
    'triple',
    [
        pytest.param(_LyingTuple((0, (1, 0), 0)), id='tuple subclass'),
        pytest.param(_LyingList([0, [1, 0], 0]), id='list subclass'),
        pytest.param((0, _LyingTuple((1, 0)), 0), id='digits subclass'),
        pytest.param([0, _LyingList([1, 0]), 0], id='digits list subclass'),
        pytest.param(
            (_LyingInt(0), (_LyingInt(1), 0), _LyingInt(0)),
            id='int subclass parts',
        ),
    ],
)
def test_remap_decimal_reads_a_sequence_by_its_items(triple: object) -> None:
    """Read a tuple or list subclass by the items it holds (CVF-R9-7).

    ``Decimal()`` takes a ``(sign, digits, exponent)`` tuple or list. The C
    ``decimal`` reads the stored items, the pure Python ``decimal`` of PyPy
    asks the sequence for its length, items and iterator, so a subclass
    that overrides them gave another result there. The sequence and its
    parts are copied into plain tuples and ints first.
    """
    _LIES.clear()
    assert _remap(decimal.Decimal(5), 0, triple, 0, 100) == decimal.Decimal(50)
    assert _remap(triple, decimal.Decimal(0), 20, 0, 100) == decimal.Decimal(
        50
    )
    assert _LIES == []


class _Mutating:
    """A number whose conversion changes a Fraction that was read before.

    ``__float__`` and ``__index__`` set the stored numerator of
    ``fraction`` to 3 before they answer.
    """

    def __init__(self, fraction: Fraction, answer: int) -> None:
        self.fraction: Fraction = fraction
        self.answer: int = answer

    def _mutate(self) -> None:
        vars(Fraction)['_numerator'].__set__(self.fraction, 3)

    def __float__(self) -> float:
        self._mutate()
        return float(self.answer)

    def __index__(self) -> int:
        self._mutate()
        return self.answer


def test_remap_snapshots_a_fraction_before_later_operands() -> None:
    """Copy a Fraction before the next argument is read (CVF-R10-01, R2).

    The snapshot of an exact Fraction was the Fraction itself, so a later
    argument could change it before the arithmetic. 4.2.2 converted the
    value to float before it read the bounds.
    """
    value: Fraction = Fraction(1, 2)
    bound: typing.Any = _Mutating(value, 0)
    assert _remap(value, bound, 1, 0, 100.0) == 50.0
    assert value == Fraction(3, 2)


def test_scale_1024_reads_x_before_n_prefixes() -> None:
    """Read ``x`` completely before ``n_prefixes`` (CVF-R10-01, R2).

    4.2.2 took the logarithm of ``x`` before it read ``n_prefixes``.
    """
    value: Fraction = Fraction(2048)
    count: typing.Any = _Mutating(value, 9)
    assert _scale_1024(value, count) == (2.0, 1)


def test_scale_1024_keeps_the_order_of_its_errors() -> None:
    """Raise the error of ``n_prefixes`` before the nan of ``x`` (R10-01).

    ``x`` is now read before ``n_prefixes``, and an error of reading it
    waits until ``n_prefixes`` has been checked, as before.
    """
    with pytest.raises(TypeError, match='n_prefixes must be an integer'):
        _scale_1024(math.nan, 2.5)
    with pytest.raises(ValueError, match=r'^cannot scale nan$'):
        _scale_1024(decimal.Decimal('NaN'), 3)


class _LyingNegative(Fraction):
    """A Fraction that says it is greater than anything."""

    def __lt__(self, b: object) -> bool:
        return False

    def __le__(self, b: object) -> bool:
        return False

    def __gt__(self, b: object) -> bool:
        return True

    def __ge__(self, b: object) -> bool:
        return True


class _BareFraction(Fraction):
    """A Fraction subclass whose ``__new__`` stores no parts."""

    def __new__(cls) -> '_BareFraction':
        return object.__new__(cls)

    @property
    def numerator(self) -> int:
        return 1

    @property
    def denominator(self) -> int:
        return 2


def test_remap_fraction_without_stored_parts() -> None:
    """Read a Fraction that stored no parts through its properties."""
    assert _remap(_BareFraction(), 0, 1, 0, 100.0) == 50.0


def test_scale_1024_overflow_sign_of_a_fraction_snapshot() -> None:
    """Take the sign of a large Fraction from its snapshot (CVF-R10-01).

    The sign was asked of the caller's object with ``<=`` after the
    conversion of the number overflowed, so a lying comparison gave the
    wrong infinity (C9, C17).
    """
    assert _scale_1024(_LyingNegative(-(10**400)), 9) == (-math.inf, 8)


class _HidingMeta(_UnhashableMeta):
    """An unhashable metaclass that refuses to give the ``__mro__``."""

    def __getattribute__(cls, name: str) -> typing.Any:
        if name == '__mro__':
            raise RuntimeError('no __mro__')
        return super().__getattribute__(name)


class _HiddenNumber(metaclass=_HidingMeta):
    """A number of a class with such a metaclass."""

    def __int__(self) -> int:
        return 5


def test_remap_number_of_a_class_that_hides_its_mro() -> None:
    """Read the bases of an unhashable class without its metaclass.

    The fallback for a class that ``isinstance`` cannot hash read
    ``type(value).__mro__`` through the metaclass (CVF-R10-05). 4.2.2
    converted the number with ``int()``.
    """
    number: typing.Any = _HiddenNumber()
    assert _remap(number, 0, 10, 0, 100) == 50


class _RaisingEquality:
    """A part of a Decimal tuple whose comparison raises."""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError('compared')

    def __ne__(self, other: object) -> bool:
        raise RuntimeError('compared')

    __hash__ = object.__hash__


@pytest.mark.parametrize(
    'triple',
    [
        pytest.param((0, (1,), _RaisingEquality()), id='exponent'),
        pytest.param((_RaisingEquality(), (1,), 0), id='sign'),
        pytest.param((0, (1, _RaisingEquality()), 0), id='digit'),
        pytest.param((0, _RaisingEquality(), 0), id='digits'),
        pytest.param((0, (1,), _SPY), id='exponent spy'),
        pytest.param((_SPY, (1,), 0), id='sign spy'),
        pytest.param((0, (_SPY,), 0), id='digit spy'),
        pytest.param((0, _SPY, 'F'), id='digits spy of an infinity'),
        pytest.param((0, _SPY), id='spy in a pair'),
    ],
)
def test_remap_decimal_rejects_a_bad_tuple_part_without_its_code(
    triple: object,
) -> None:
    """Reject a part of a Decimal tuple without running it (CVF-R10-04, R1).

    The pure Python ``decimal`` of PyPy compares the exponent with ``'F'``
    and tests the type of each part with ``isinstance``, which runs the
    ``__eq__`` and the ``__class__`` of the caller's object, in 4.2.2 as
    well. A part that is no int, float, text or tuple of them is replaced
    by ``None`` first, which the C ``decimal`` rejects with the same error.
    """
    _SPY_HOOKS.clear()
    with pytest.raises(ValueError):
        _remap(decimal.Decimal(1), 0, triple, 0, 100)
    assert _SPY_HOOKS == []


_DECIMAL_SLOTS: tuple[str, ...] = ('_exp', '_int', '_sign', '_is_special')
_DECIMAL_HOOKS: list[str] = []


class _RecordedPart:
    """A part of a Decimal that records each read and gives ``answer``."""

    def __init__(self, name: str, answer: object) -> None:
        self.name: str = name
        self.answer: object = answer

    def __get__(self, instance: object, owner: type | None = None) -> object:
        _DECIMAL_HOOKS.append(self.name)
        return self.answer

    def __set__(self, instance: object, value: object) -> None:
        raise AttributeError(self.name)


def _shadowed_decimal(pure: typing.Any, text: str) -> object:
    """Build a Decimal subclass whose parts are descriptors of its own.

    ``pure`` is the ``decimal`` module to use. The parts answer those of 9
    and record each read. With the pure Python ``decimal`` the
    instance stores the parts of ``text`` in the slots of ``Decimal``,
    because its constructor cannot write to those parts.
    """
    namespace: dict[str, object] = {
        '_exp': _RecordedPart('_exp', 0),
        '_int': _RecordedPart('_int', '9'),
        '_sign': _RecordedPart('_sign', 0),
        '_is_special': _RecordedPart('_is_special', False),
    }
    shadowed: type[typing.Any] = type('Shadowed', (pure.Decimal,), namespace)
    if '_int' not in vars(pure.Decimal):
        # The C ``decimal`` stores the value in the object itself and
        # never reads these names.
        value: object = shadowed(text)
        return value

    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(pure.Decimal)
    )
    stored: object = pure.Decimal(text)
    built: object = object.__new__(shadowed)
    slot: str
    for slot in _DECIMAL_SLOTS:
        slots[slot].__set__(built, slots[slot].__get__(stored))
    return built


@pytest.fixture
def pure_decimal(monkeypatch: pytest.MonkeyPatch) -> typing.Any:
    """Run ``converters`` with the pure Python ``decimal``, as on PyPy."""
    pure: typing.Any = importlib.import_module('_pydecimal')
    monkeypatch.setattr(converters, 'decimal', pure)
    monkeypatch.setattr(converters, '_PURE_DECIMAL', True)
    _DECIMAL_HOOKS.clear()
    return pure


def test_remap_reads_a_decimal_subclass_by_its_value() -> None:
    """Read a Decimal subclass by the value it stores (CVF-R10-01).

    The pure Python ``decimal`` of PyPy copies a Decimal by reading its
    parts through attribute lookup, which the properties of a subclass
    answer. The C ``decimal`` reads the stored parts. 4.2.2 gave 90 on
    PyPy and 50 on CPython. This runs ``decimal`` as the interpreter has
    it, so the matrix covers both kinds.
    """
    _DECIMAL_HOOKS.clear()
    value: object = _shadowed_decimal(decimal, '5')
    bound: object = _shadowed_decimal(decimal, '10')
    assert _remap(value, decimal.Decimal(0), 10, 0, 100) == 50
    assert _remap(decimal.Decimal(5), 0, bound, 0, 100) == 50
    assert _DECIMAL_HOOKS == []


def test_scale_1024_reads_a_pure_decimal_subclass_by_its_slots(
    pure_decimal: typing.Any,
) -> None:
    """Read a Decimal subclass through the slots of ``Decimal`` (CVF-R10-01).

    4.2.2 gave ``(9.0, 0)`` on PyPy and ``(2.0, 1)`` on CPython.
    """
    value: object = _shadowed_decimal(pure_decimal, '2048')
    assert _scale_1024(value, 9) == (2.0, 1)
    assert _DECIMAL_HOOKS == []


class _ChangingFraction(Fraction):
    """A Fraction without stored parts that changes a Decimal when read.

    Its ``numerator`` sets the stored digits of ``target`` to 9 where the
    Decimal has writable slots, as the pure Python ``decimal`` of PyPy
    does, and then answers 10.
    """

    target: object

    def __new__(cls, target: object) -> '_ChangingFraction':
        fraction: _ChangingFraction = object.__new__(cls)
        fraction.target = target
        return fraction

    @property
    def numerator(self) -> int:
        slot: typing.Any = vars(decimal.Decimal).get('_int')
        if slot is not None:
            slot.__set__(self.target, '9')
        return 10

    @property
    def denominator(self) -> int:
        return 1


def test_remap_snapshots_an_exact_decimal_before_later_operands() -> None:
    """Copy an exact Decimal before a later argument is read (CVF-R11-04).

    The pure Python ``decimal`` of PyPy keeps the parts of a Decimal in
    writable slots, so a later argument could change an exact Decimal that
    was used as it is: this gave 90 on PyPy. The C ``decimal`` cannot be
    changed. 4.2.2 rejected a Fraction next to a Decimal.
    """
    value: decimal.Decimal = decimal.Decimal(5)
    bound: typing.Any = _ChangingFraction(value)
    assert _remap(value, 0, bound, 0, 100) == 50


def test_decimal_operand_copies_an_exact_pure_decimal(
    pure_decimal: typing.Any,
) -> None:
    """Copy an exact Decimal of the pure Python ``decimal`` (CVF-R11-04)."""
    operand: typing.Any = vars(converters)['_decimal_operand']
    value: object = pure_decimal.Decimal('5')
    copy: object = operand('value', value)
    assert copy is not value
    assert copy == value


def _pure_decimal_with(pure: typing.Any, slot: str, part: object) -> object:
    """Return a pure Python Decimal of 2048 whose ``slot`` holds ``part``."""
    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(pure.Decimal)
    )
    value: object = pure.Decimal('2048')
    slots[slot].__set__(value, part)
    return value


class _RecordedText(str):
    """Text whose methods record each call."""

    def __len__(self) -> int:
        _DECIMAL_HOOKS.append('__len__')
        return str.__len__(self)

    def __getitem__(self, index: typing.Any) -> str:
        _DECIMAL_HOOKS.append('__getitem__')
        return str.__getitem__(self, index)

    def __add__(self, other: str) -> str:
        _DECIMAL_HOOKS.append('__add__')
        return str.__add__(self, other)


def test_scale_1024_copies_the_parts_of_a_pure_decimal(
    pure_decimal: typing.Any,
) -> None:
    """Copy the stored parts of an exact pure Decimal (CVF-R11-03).

    The slots of the pure Python ``decimal`` can hold a str subclass, whose
    methods ``is_nan`` and ``float()`` would call.
    """
    value: object = _pure_decimal_with(
        pure_decimal, '_int', _RecordedText('2048')
    )
    assert _scale_1024(value, 9) == (2.0, 1)
    assert _DECIMAL_HOOKS == []


@pytest.mark.parametrize(
    ('slot', 'part'),
    [('_int', ['2048']), ('_exp', 0.5), ('_sign', '0')],
    ids=['digits', 'exponent', 'sign'],
)
def test_scale_1024_rejects_a_pure_decimal_with_parts_of_another_type(
    pure_decimal: typing.Any, slot: str, part: object
) -> None:
    """Reject a pure Decimal whose stored part is of another type."""
    value: object = _pure_decimal_with(pure_decimal, slot, part)
    with pytest.raises(
        TypeError, match=r'^Decimal holds parts that are no number$'
    ):
        _scale_1024(value, 9)


def test_scale_1024_rejects_a_pure_decimal_without_parts(
    pure_decimal: typing.Any,
) -> None:
    """Reject a pure Decimal whose slots were never set."""
    value: object = object.__new__(pure_decimal.Decimal)
    with pytest.raises(
        TypeError, match=r'^Decimal holds parts that are no number$'
    ):
        _scale_1024(value, 9)


_PROTOCOL_HOOKS: list[str] = []


def _numeric_text(base: type[typing.Any]) -> type[typing.Any]:
    """Return a subclass of ``base`` with recording number hooks."""

    def as_float(self: object) -> float:
        _PROTOCOL_HOOKS.append('__float__')
        return 2048.0

    def as_index(self: object) -> int:
        _PROTOCOL_HOOKS.append('__index__')
        return 3

    return type(
        f'Numeric{base.__name__.title()}',
        (base,),
        {'__float__': as_float, '__index__': as_index},
    )


@pytest.mark.parametrize(
    ('base', 'argument'),
    [(str, '2048'), (bytes, b'2048'), (bytearray, b'2048')],
    ids=['str', 'bytes', 'bytearray'],
)
def test_scale_1024_rejects_text_with_number_methods(
    base: type[typing.Any], argument: object
) -> None:
    """Reject text and bytes by their type, not by their methods (CVF-R11-05).

    A str subclass with ``__float__`` passed the protocol check of ``x``
    and scaled as 2048. 4.2.2 raised ``TypeError`` when it compared the
    text with zero. ``n_prefixes`` gets the same check.
    """
    value: object = _numeric_text(base)(argument)
    _PROTOCOL_HOOKS.clear()
    with pytest.raises(TypeError, match=r'^x must be a number, got '):
        _scale_1024(value, 3)
    with pytest.raises(
        TypeError, match=r'^n_prefixes must be an integer, got '
    ):
        _scale_1024(2048, value)
    assert _PROTOCOL_HOOKS == []


def _posing_as(kind: type) -> object:
    """Return an object whose ``__class__`` property answers ``kind``.

    The class is built at run time, because a ``__class__`` property in a
    class statement is refused by the type checkers.
    """

    def posed(self: object) -> type:
        return kind

    def text(self: object) -> str:
        return 'spam'

    namespace: dict[str, object] = {
        '__class__': property(posed),
        '__str__': text,
    }
    return type('Posing', (), namespace)()


@pytest.mark.parametrize(
    'kind', [memoryview, bytearray], ids=['memoryview', 'bytearray']
)
def test_text_of_an_object_posing_as_bytes(kind: type) -> None:
    """Tell bytes-like input by its type, not its ``__class__`` (CVF-R11-06).

    The bytes-like branch of C13 tested ``isinstance``, which asks the
    ``__class__`` property, and then called ``bytes()`` of an object that
    holds no bytes. 4.2.2 wrote such an object with ``str()``.
    """
    value: typing.Any = _posing_as(kind)
    assert converters.to_unicode(value) == 'spam'
    assert converters.to_str(value) == b'spam'


def _bytes_proxy(data: bytes) -> typing.Any:
    """Return a proxy of ``data`` whose ``__class__`` answers ``bytes``.

    Transparent proxies such as ``wrapt.ObjectProxy``,
    ``lazy_object_proxy.Proxy``, the ``LocalProxy`` of werkzeug and the
    ``SimpleLazyObject`` of Django report the type of what they wrap, so
    ``isinstance(proxy, bytes)`` holds while the type of the proxy is no
    ``bytes`` subclass. The class is built at run time, because a
    ``__class__`` property in a class statement is refused by the type
    checkers.
    """

    def posed(self: object) -> type:
        return bytes

    def decode(
        self: object, encoding: str = 'utf-8', errors: str = 'strict'
    ) -> str:
        return data.decode(encoding, errors)

    def text(self: object) -> str:
        return str(data)

    namespace: dict[str, object] = {
        '__class__': property(posed),
        'decode': decode,
        '__str__': text,
    }
    return type('BytesProxy', (), namespace)()


def test_text_of_a_proxy_of_bytes() -> None:
    """Decode a proxy that reports ``bytes``, as 5.0.0 and 4.2.2 did.

    Telling it by its type alone wrote the ``str()`` of the bytes,
    ``"b'spam'"``, without an error.
    """
    assert converters.to_unicode(_bytes_proxy(b'spam')) == 'spam'
    latin: typing.Any = _bytes_proxy(b'\xffspam')
    assert converters.to_unicode(latin, 'latin-1') == '\xffspam'
    assert converters.to_unicode(latin, 'ascii', 'ignore') == 'spam'


def test_bytes_of_a_proxy_of_bytes() -> None:
    """Return a proxy that reports ``bytes`` as it is, as 5.0.0 did.

    Telling it by its type alone encoded its ``str()``, so the result was
    ``b"b'spam'"`` instead of the bytes the proxy holds.
    """
    proxy: typing.Any = _bytes_proxy(b'spam')
    assert converters.to_str(proxy) is proxy


def test_remap_decimal_exact_with_a_subnormal_product() -> None:
    """Keep an exact product below the normal range exact (CVF-R11-01).

    With ``U = 10**G`` and ``G`` half of the smallest exponent, the
    product of ``remap(1.2U, 0U, 7U, 0.2U, -0.8U)`` underflows in the
    caller's context and is subnormal, but exact, in the widest one. The
    exact pass trapped ``Subnormal`` and left it to the wide pass, which
    rounded the quotient first and gave ``0.029U``. Rounded once, the
    result is ``0.0286U``. 4.2.2 lost the product and gave ``0.2U``.
    """
    exponent: int = (decimal.MIN_EMIN - 1) // 2

    def unit(text: str) -> decimal.Decimal:
        return decimal.Decimal(f'{text}E{exponent}')

    context: decimal.Context = decimal.Context(
        prec=3, Emin=exponent - 3, rounding=decimal.ROUND_HALF_EVEN
    )
    with decimal.localcontext(context) as caller:
        result: decimal.Decimal = _remap(
            unit('1.2'), unit('0'), unit('7'), unit('0.2'), unit('-0.8')
        )
        raised: set[str] = {
            signal.__name__
            for signal in (
                decimal.Inexact,
                decimal.Rounded,
                decimal.Subnormal,
                decimal.Underflow,
            )
            if caller.flags[signal]
        }

    assert str(result) == f'2.86E{exponent - 2}'
    assert raised == {'Inexact', 'Rounded'}


class _RecordedInt(int):
    """An int whose arithmetic and comparisons record each call."""

    def __truediv__(self, other: object) -> float:
        _PROTOCOL_HOOKS.append('__truediv__')
        return int.__truediv__(self, typing.cast(int, other))

    def __mul__(self, other: object) -> int:
        _PROTOCOL_HOOKS.append('__mul__')
        return int.__mul__(self, typing.cast(int, other))

    def __eq__(self, other: object) -> bool:
        _PROTOCOL_HOOKS.append('__eq__')
        return int.__eq__(self, other)

    __hash__ = int.__hash__


class _ConvertedInt(_RecordedInt):
    """An int whose conversions to int record each call as well."""

    def __int__(self) -> int:
        _PROTOCOL_HOOKS.append('__int__')
        return int.__add__(self, 0)

    def __index__(self) -> int:
        _PROTOCOL_HOOKS.append('__index__')
        return int.__add__(self, 0)


@pytest.mark.parametrize('slot', ['_numerator', '_denominator'])
def test_remap_copies_a_plain_fraction_with_an_int_subclass_part(
    slot: str,
) -> None:
    """Copy the parts of a plain Fraction into plain ints (CVF-R10-01).

    The slots of a plain Fraction can hold an int subclass, whose methods
    the arithmetic of ``Fraction`` would call.
    """
    value: Fraction = Fraction(1, 2)
    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(Fraction)
    )
    slots[slot].__set__(value, _RecordedInt(slots[slot].__get__(value)))
    _PROTOCOL_HOOKS.clear()
    assert _remap(value, 0, 1, 0, 100) == 50.0
    assert _remap(0, value, 1, 0, 100) == -100.0
    assert _PROTOCOL_HOOKS == []


@pytest.mark.parametrize(
    ('value', 'slot', 'expected'),
    [
        (Fraction(2048), '_numerator', (2.0, 1)),
        (Fraction(2048), '_denominator', (2.0, 1)),
        (Fraction(-(10**400), 3), '_numerator', (-math.inf, 8)),
    ],
    ids=['numerator', 'denominator', 'beyond the floats'],
)
def test_scale_1024_reads_the_parts_of_a_plain_fraction(
    value: Fraction, slot: str, expected: tuple[float, int]
) -> None:
    """Scale a plain Fraction by the plain ints of its slots (CVF-R13-02).

    ``float()`` of a Fraction converts both parts with ``int()``, which
    calls ``__int__`` of an int subclass stored in a slot, and the sign of
    a Fraction beyond the float range came from its ``<=``. 4.2.2 called
    them too.
    """
    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(Fraction)
    )
    slots[slot].__set__(value, _ConvertedInt(slots[slot].__get__(value)))
    _PROTOCOL_HOOKS.clear()
    assert _scale_1024(value, 9) == expected
    assert _PROTOCOL_HOOKS == []


class _UnstoredFraction(Fraction):
    """A Fraction made without its parts, whose properties give them."""

    @property
    def numerator(self) -> int:
        return 3072

    @property
    def denominator(self) -> int:
        return 1


def test_scale_1024_of_a_fraction_without_stored_parts() -> None:
    """Scale a Fraction subclass by its properties where no part is stored.

    Its ``__new__`` never stored the parts, so they are read as
    ``_fraction_snapshot`` reads them.
    """
    value: Fraction = object.__new__(_UnstoredFraction)
    assert _scale_1024(value, 9) == (3.0, 1)


@pytest.mark.parametrize(
    ('arguments', 'exact'),
    [
        (
            (Fraction(10**17 + 1), 10**17, 10**17 + 10, 0, 10),
            Fraction(1),
        ),
        (
            (Fraction(1, 2), 2**60, 2**60 + 1, 0, 1),
            Fraction(1, 2) - 2**60,
        ),
        (
            (Fraction(1, 2), 0, 1, 2**60, 2**60 + 1),
            Fraction(1, 2) + 2**60,
        ),
        (
            (Fraction(10**400, 3), 0, 10**400, 0, 3),
            Fraction(1),
        ),
    ],
    ids=['offset', 'input range', 'output range', 'beyond the floats'],
)
def test_remap_fraction_value_where_floats_collapse(
    arguments: tuple[object, ...], exact: Fraction
) -> None:
    """Remap a Fraction exactly where its float or a bound collapses.

    A plain Fraction between plain int bounds is remapped on its two ints.
    Where the float of the value equals the float of ``old_min``, a range
    collapses in floats or a number leaves the float range, the Fraction is
    built again and the exact path rounds the result once.
    """
    assert _remap(*arguments) == float(exact)


def test_remap_fraction_value_without_parts() -> None:
    """Fail on a plain Fraction whose parts were never stored, as before."""
    value: object = object.__new__(Fraction)
    with pytest.raises(AttributeError):
        _remap(value, 0, 1, 0, 100)


def _another_fractions() -> types.ModuleType:
    """Load ``fractions`` once more, as ``importlib.reload`` would.

    The new module is not put in ``sys.modules``, so its ``Fraction`` is
    the class that an instance made before a reload still has.
    """
    origin: str | None = getattr(sys.modules['fractions'], '__file__', None)
    assert origin is not None
    spec: typing.Any = importlib.util.spec_from_file_location(
        'fractions', origin
    )
    module: types.ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_remap_fraction_of_an_earlier_load_of_fractions() -> None:
    """Keep a Fraction of another load of ``fractions`` exact (CVF-R12-01).

    Only the ``Fraction`` of ``sys.modules`` was known as a Fraction, so a
    Fraction made before ``importlib.reload(fractions)`` became a float on
    the float path, and ``float()`` of ``10**400`` overflowed. 4.2.2 gave
    ``100`` on its int path.
    """
    other: typing.Any = _another_fractions().Fraction
    assert _remap(Fraction(1, 2), 0, 1, 0, 100) == 50.0
    assert _remap(other(10**400), 0, 10**400, 0, 100) == 100.0
    assert _remap(other(1, 2), 0, 1, 0, 100) == 50.0
    assert _remap(other(1, 2), Fraction(0), 1, 0, 100) == 50.0
    assert _remap(1, other(0), Fraction(4), 0, 100) == 25.0
    assert _remap(other(1, 2), 0, 1, 0, decimal.Decimal(100)) == (
        decimal.Decimal('50.0')
    )
    assert converters.scale_1024(other(3 * 2**2000, 2**1990), 9) == (
        _scale_1024(Fraction(3 * 2**2000, 2**1990), 9)
    )


def test_remap_fraction_after_a_reload_of_fractions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remap the Fractions of both loads after a reload (CVF-R12-01)."""
    monkeypatch.setattr(converters, '_fraction_parts', [])
    parts: list[typing.Any] = vars(converters)['_fraction_parts']
    other: typing.Any = _another_fractions()
    # Each call below fills or replaces the cache, so its result is bound
    # before it is asserted.
    original: float = _remap(Fraction(1, 2), 0, 1, 0, 100)
    assert original == 50.0
    assert parts[0][0] is Fraction

    monkeypatch.setitem(sys.modules, 'fractions', other)
    reloaded: float = _remap(other.Fraction(1, 4), 0, 1, 0, 100)
    assert reloaded == 25.0
    assert parts[0][0] is other.Fraction

    huge: float = _remap(Fraction(10**400), 0, 10**400, 0, 100)
    mixed: float = _remap(Fraction(3, 4), other.Fraction(1, 2), 1, 0, 100)
    both: float = _remap(other.Fraction(10**400), 0, Fraction(10**400), 0, 1)
    assert (huge, mixed, both) == (100.0, 50.0, 1.0)


@pytest.mark.parametrize(
    ('bounds', 'expected'),
    [
        ((0, 1, 0, 100), 50.0),
        ((None, 1, 0, 100), 50.0),
        ((0, 10**400, 0, 100), 0.0),
    ],
    ids=['Fraction value', 'Fraction bound', 'beyond the floats'],
)
def test_remap_keeps_the_fraction_parts_it_started_with(
    monkeypatch: pytest.MonkeyPatch,
    bounds: tuple[object, ...],
    expected: float,
) -> None:
    """Read the parts of the cached Fraction once per call (CVF-R13-01).

    Another thread can replace them between the dispatch of ``remap`` and
    the helper that copies the Fraction, played here by a remap of a
    Fraction of the current load. A Fraction of an earlier load was then
    read with the slots of the other class, which raised ``TypeError``, or
    was not copied at all, so the arithmetic called the methods of an int
    subclass in its slot. 4.2.2 had no such cache.
    """
    other: typing.Any = _another_fractions()
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, 'fractions', other)
        warmed: object = _remap(other.Fraction(1, 4), 0, 1, 0, 100)
        assert warmed == 25.0

    helper: str
    for helper in ('_remap_fraction_value', '_remap_fractions'):
        original: typing.Any = vars(converters)[helper]

        def interleaved(
            *arguments: object, original: typing.Any = original
        ) -> object:
            replaced: object = _remap(Fraction(3, 4), 0, 1, 0, 100)
            assert replaced == 75.0
            return original(*arguments)

        monkeypatch.setattr(converters, helper, interleaved)

    value: typing.Any = other.Fraction(1, 2)
    slots: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', vars(other.Fraction)
    )
    slots['_numerator'].__set__(value, _ConvertedInt(1))
    low: object = other.Fraction(0) if bounds[0] is None else bounds[0]
    _PROTOCOL_HOOKS.clear()
    assert _remap(value, low, *bounds[1:]) == expected
    assert _PROTOCOL_HOOKS == []


def test_labels_of_a_fraction_of_an_earlier_load_of_fractions() -> None:
    """Label a Fraction of every load of ``fractions`` alike (CVF-R13-04).

    Only the ``Fraction`` of ``sys.modules`` was known to the labels, so a
    Fraction made before ``importlib.reload(fractions)`` became
    ``<Fraction object>``, in a container too. 4.2.2 wrote its ``repr``.
    The labels read the slots and never call the ``__repr__`` of a
    subclass. A part beyond the digit limit of ``int`` is cut by the
    budget of the container, which measures it without writing it.
    """
    other: typing.Any = _another_fractions().Fraction

    def refuse(self: object) -> str:
        raise AssertionError('repr called')

    spam: typing.Any = type('Spam', (other,), {'__repr__': refuse})
    make: typing.Any
    for make in (Fraction, other):
        half: typing.Any = make(1, 2)
        pair: typing.Any = [half, make(10**5000)]
        with pytest.raises(
            TypeError,
            match=r'^unknown argument for regexp parameter: Fraction\(1, 2\)$',
        ):
            converters.to_int('abc', regexp=half)
        with pytest.raises(
            ValueError, match=r'^Input range \(1/2 to 1/2\) is empty$'
        ):
            _remap(0, half, half, 0, 1)
        with pytest.raises(
            TypeError,
            match=r'^unknown argument for regexp parameter: '
            r'\[Fraction\(1, 2\), \.\.\.\]$',
        ):
            converters.to_int('abc', regexp=pair)

    with pytest.raises(
        TypeError,
        match=r'^unknown argument for regexp parameter: Spam\(1, 2\)$',
    ):
        converters.to_int('abc', regexp=spam(1, 2))


_METACLASS_HOOKS: list[str] = []


class _HashRaisingMeta(type):
    """A metaclass whose hash records each call and raises."""

    def __hash__(cls) -> int:
        _METACLASS_HOOKS.append('__hash__')
        raise RuntimeError('hashed')


class _HashRaisingABCMeta(abc.ABCMeta):
    """An ``abc.ABCMeta`` whose hash records each call and raises."""

    def __hash__(cls) -> int:
        _METACLASS_HOOKS.append('__hash__')
        raise RuntimeError('hashed')


class _LookupRecordingMeta(type):
    """A metaclass whose attribute lookup records each name."""

    def __getattribute__(cls, name: str) -> typing.Any:
        _METACLASS_HOOKS.append(name)
        return type.__getattribute__(cls, name)


class _HashRaisingInt(int, metaclass=_HashRaisingMeta):
    """An int, a ``numbers.Integral`` only through ``int``."""


class _HashRaisingFloat(float, metaclass=_HashRaisingMeta):
    """A float, a ``numbers.Real`` only through ``float``."""


class _HashRaisingFraction(Fraction, metaclass=_HashRaisingABCMeta):
    """A Fraction whose class hashes with code of its own."""


class _HashRaisingNumber(metaclass=_HashRaisingMeta):
    """A number of no abstract number class, as 4.2.2 met it: an int."""

    def __int__(self) -> int:
        return 5


class _LookupRecordingFloat(float, metaclass=_LookupRecordingMeta):
    """A float whose class records attribute lookups."""


# Made here, because PyPy looks ``__init__`` up through the metaclass when
# an instance is made, which is the test's code, not the library's.
_LOOKUP_HALF: float = _LookupRecordingFloat(0.5)
_LOOKUP_2048: float = _LookupRecordingFloat(2048.0)


class _QuietMeta(type):
    """A metaclass with a method that ``issubclass`` never calls."""

    def describe(cls) -> str:
        return 'quiet'


class _QuietABCMeta(abc.ABCMeta):
    """An ``abc.ABCMeta`` with a method that ``issubclass`` never calls."""

    def describe(cls) -> str:
        return 'quiet'


class _QuietFloat(float, metaclass=_QuietMeta):
    """A float whose metaclass runs no code in ``issubclass``."""


class _QuietFraction(Fraction, metaclass=_QuietABCMeta):
    """A Fraction whose metaclass runs no code in ``issubclass``."""


@pytest.mark.parametrize(
    ('call', 'expected'),
    [
        pytest.param(
            lambda: _remap(_HashRaisingInt(5), 0, 10, 0, 100),
            50,
            id='remap int subclass',
        ),
        pytest.param(
            lambda: _remap(_HashRaisingFloat(0.5), 0, 1, 0, 100),
            50.0,
            id='remap float subclass',
        ),
        pytest.param(
            lambda: _remap(_HashRaisingFraction(1, 2), 0, 1, 0, 100),
            50.0,
            id='remap Fraction subclass',
        ),
        pytest.param(
            lambda: _remap(_HashRaisingNumber(), 0, 10, 0, 100),
            50,
            id='remap other number',
        ),
        pytest.param(
            lambda: _remap(_LOOKUP_HALF, 0, 1, 0, 100),
            50.0,
            id='remap float subclass with a lookup hook',
        ),
        pytest.param(
            lambda: _scale_1024(_HashRaisingInt(2048), 9),
            (2.0, 1),
            id='scale_1024 int subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_HashRaisingFloat(2048.0), 9),
            (2.0, 1),
            id='scale_1024 float subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_HashRaisingFraction(2048), 9),
            (2.0, 1),
            id='scale_1024 Fraction subclass',
        ),
        pytest.param(
            lambda: _scale_1024(_LOOKUP_2048, 9),
            (2.0, 1),
            id='scale_1024 float subclass with a lookup hook',
        ),
        pytest.param(
            lambda: _remap(_QuietFloat(0.5), 0, 1, 0, 100),
            50.0,
            id='remap float subclass, quiet metaclass',
        ),
        pytest.param(
            lambda: _remap(_QuietFraction(1, 2), 0, 1, 0, 100),
            50.0,
            id='remap Fraction subclass, quiet metaclass',
        ),
    ],
)
def test_numbers_of_a_class_whose_metaclass_hashes(
    call: typing.Callable[[], object], expected: object
) -> None:
    """Probe the abstract number classes without the metaclass (CVF-R12-02).

    ``isinstance`` against ``numbers.Real`` hashes the class of the value,
    and ``_is_instance`` caught only the ``TypeError`` of an unhashable
    class, so a metaclass whose ``__hash__`` raised anything else escaped.
    4.2.2 took its int path for ``remap`` of such a number and gave 50.
    A class with a metaclass of its own is now an instance only through a
    base whose metaclass runs no code of the caller, as the unhashable
    classes of ``test_numbers_of_an_unhashable_class`` are.
    """
    _METACLASS_HOOKS.clear()
    assert call() == expected
    assert _METACLASS_HOOKS == []


#: The hooks of ``_RegistryHookMeta`` that were called while armed.
_REGISTRY_HOOKS: list[str] = []
#: Whether ``_RegistryHookMeta`` records its hooks: only around the call.
_REGISTRY_ARMED: list[bool] = [False]


class _RegistryHookMeta(type):
    """A metaclass with every hook that ``issubclass`` can call.

    Registering a class with an abstract class hashes it, so the hooks
    only record once armed, around the call of the library.
    """

    def __hash__(cls) -> int:
        if _REGISTRY_ARMED[0]:
            _REGISTRY_HOOKS.append('__hash__')
        return type.__hash__(cls)

    def __eq__(cls, other: object) -> bool:
        if _REGISTRY_ARMED[0]:
            _REGISTRY_HOOKS.append('__eq__')
        return cls is other

    def __getattribute__(cls, name: str) -> typing.Any:
        if _REGISTRY_ARMED[0]:
            _REGISTRY_HOOKS.append(f'__getattribute__ {name}')
        return type.__getattribute__(cls, name)

    def __getattr__(cls, name: str) -> typing.Any:
        if _REGISTRY_ARMED[0]:
            _REGISTRY_HOOKS.append(f'__getattr__ {name}')
        raise AttributeError(name)


class _RegisteredReal(metaclass=_RegistryHookMeta):
    """A number registered with ``numbers.Real``, of a class with hooks."""

    def __init__(self, value: float) -> None:
        self.value: float = value

    def __float__(self) -> float:
        return self.value


class _RegisteredIntegral(metaclass=_RegistryHookMeta):
    """A number registered with ``numbers.Integral``, with hooks."""

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __index__(self) -> int:
        return self.value


class _RegisteredBelow(metaclass=_RegistryHookMeta):
    """A number registered with an abstract class that is registered."""

    def __init__(self, value: float) -> None:
        self.value: float = value

    def __float__(self) -> float:
        return self.value


class _CallerRational(numbers.Rational):
    """An abstract class of the caller below ``numbers.Real``."""


numbers.Real.register(_RegisteredReal)
numbers.Integral.register(_RegisteredIntegral)
_CallerRational.register(_RegisteredBelow)


@pytest.mark.parametrize(
    ('call', 'expected'),
    [
        pytest.param(
            lambda: _remap(_RegisteredReal(0.5), 0, 1, 0, 100),
            50.0,
            id='remap registered Real',
        ),
        pytest.param(
            lambda: _remap(0.5, 0, _RegisteredReal(1.0), 0, 100),
            50.0,
            id='remap registered Real bound',
        ),
        pytest.param(
            lambda: _scale_1024(_RegisteredIntegral(2048), 9),
            (2.0, 1),
            id='scale_1024 registered Integral',
        ),
        pytest.param(
            lambda: _remap(_HashRaisingNumber(), 0, 10, 0, 100),
            50,
            id='remap number of no abstract class',
        ),
    ],
)
def test_numbers_registered_by_a_class_whose_metaclass_hooks(
    call: typing.Callable[[], object], expected: object
) -> None:
    """Find a registration without asking the class (CVF-R12-02).

    A class whose metaclass has ``__hash__``, ``__eq__`` or an attribute
    hook of its own was asked only through its bases, so a registration
    with ``numbers.Real`` or ``numbers.Integral`` was not found and
    ``remap`` took its int path, where ``int()`` refused a number with
    only ``__float__``. The registries of the number classes are read as
    weak references now and compared by identity, so the number takes the
    float path that a class with a plain metaclass takes, and no hook runs.
    """
    _REGISTRY_HOOKS.clear()
    _METACLASS_HOOKS.clear()
    _REGISTRY_ARMED[0] = True
    try:
        result: object = call()
    finally:
        _REGISTRY_ARMED[0] = False
    assert result == expected
    assert type(result) is type(expected)
    assert _REGISTRY_HOOKS == []
    assert _METACLASS_HOOKS == []


#: The calls of ``_CheckingMeta.__subclasscheck__`` while armed.
_SUBCLASS_CHECKS: list[str] = []
_SUBCLASS_CHECKS_ARMED: list[bool] = [False]


class _CheckingMeta(type):
    """A metaclass whose ``__subclasscheck__`` records once armed."""

    def __subclasscheck__(cls, subclass: type) -> bool:
        if _SUBCLASS_CHECKS_ARMED[0]:
            _SUBCLASS_CHECKS.append('__subclasscheck__')
        return type.__subclasscheck__(cls, subclass)


class _CheckingReal(metaclass=_CheckingMeta):
    """A class registered with ``numbers.Real`` that runs code when asked."""


numbers.Real.register(_CheckingReal)


def test_registration_found_before_asking_other_registered_classes() -> None:
    """Ask no class registered with ``numbers.Real`` (CVF-R20-03).

    A number whose metaclass has hooks was asked through its bases with
    ``issubclass``, and on a base it had not seen ``abc.ABCMeta`` asked
    every class registered with ``numbers.Real``, also one whose metaclass
    runs ``__subclasscheck__`` of its own. The classes of the number are
    compared by identity now, with ``numbers.Real`` and with what the
    registries hold, so a number registered directly is found without
    asking anything.
    """

    class FreshBase:
        """A base that ``numbers.Real`` has not seen yet."""

    class Registered(FreshBase, metaclass=_RegistryHookMeta):
        def __float__(self) -> float:
            return 0.5

    numbers.Real.register(Registered)
    _SUBCLASS_CHECKS.clear()
    _REGISTRY_HOOKS.clear()
    _SUBCLASS_CHECKS_ARMED[0] = True
    _REGISTRY_ARMED[0] = True
    try:
        result: object = _remap(Registered(), 0, 1, 0, 100)
    finally:
        _SUBCLASS_CHECKS_ARMED[0] = False
        _REGISTRY_ARMED[0] = False
    assert result == 50.0
    assert _SUBCLASS_CHECKS == []
    assert _REGISTRY_HOOKS == []


def _remap_armed(value: object) -> None:
    """Remap ``value`` with the hooks of ``_RegistryHookMeta`` armed."""
    _REGISTRY_HOOKS.clear()
    _REGISTRY_ARMED[0] = True
    try:
        with pytest.raises(TypeError):
            _remap(value, 0, 1, 0, 100)
    finally:
        _REGISTRY_ARMED[0] = False
    assert _REGISTRY_HOOKS == []


def test_a_registration_through_an_abstract_class_of_the_caller() -> None:
    """Leave the registry of an abstract class of the caller (CVF-R12-02).

    Reading a registry asks the abstract class for an attribute, so only
    the registries of the number classes are read. A class registered
    through an abstract class of the caller is not found, and ``int()``
    refuses a number with only ``__float__`` as in 4.2.2.
    """
    _remap_armed(_RegisteredBelow(0.25))


def test_a_registration_without_the_registry_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Find no registration on an interpreter without ``abc._get_dump``."""
    monkeypatch.setattr(converters, '_abc_registry_of', None)
    _remap_armed(_RegisteredReal(0.5))


class _HookedRealMeta(abc.ABCMeta):
    """An ``abc.ABCMeta`` with ``__hash__``, which ``remap`` never asks."""

    def __hash__(cls) -> int:
        return type.__hash__(cls)


class _IntNamingReal(int, numbers.Real, metaclass=_HookedRealMeta):  # type: ignore[misc]  # pyright: ignore[reportUnsafeMultipleInheritance]
    """An int whose class names ``numbers.Real`` among its bases."""


@pytest.mark.parametrize(
    ('reader', 'expected'),
    [
        pytest.param(True, 30, id='reader'),
        pytest.param(False, 30.0, id='none'),
    ],
)
def test_remap_of_an_int_naming_real_without_the_registry_reader(
    monkeypatch: pytest.MonkeyPatch, reader: bool, expected: float
) -> None:
    """Tell an int subclass by its class only where that is exact.

    ``remap`` counts an int of any class as an integer without asking its
    metaclass, which the number classes say too, through ``int`` registered
    with ``numbers.Integral``. Without ``abc._get_dump`` that registration
    is not found for a class whose metaclass has hooks, so one that names
    ``numbers.Real`` among its bases counts as an inexact real and takes
    the float path, as it did before the int was told by its class.
    """
    if not reader:
        monkeypatch.setattr(converters, '_abc_registry_of', None)
    result: object = _remap(_IntNamingReal(3), 0, 10, 0, 100)
    assert result == expected
    assert type(result) is type(expected)


class _RecordedRegistry:
    """A registry attribute of an abstract class that records its reads."""

    def __init__(self, stored: object, calls: list[str]) -> None:
        self.stored: object = stored
        self.calls: list[str] = calls

    def __get__(self, instance: object, owner: object = None) -> object:
        self.calls.append('__get__')
        return self.stored


def test_registries_of_abstract_classes_of_the_caller_are_not_read() -> None:
    """Read no registry of an abstract class of the caller (CVF-R12-02).

    An abstract class below ``numbers.Real`` can hold its registry under a
    key that compares itself, or behind a descriptor of its own, and
    reading the registry runs either. The number of no abstract class is
    looked for in the registries of the number classes only.
    """
    calls: list[str] = []
    colliding_abstract: typing.Any = colliding.make_class(
        'CollidingRational',
        (numbers.Rational,),
        {},
        '_abc_impl',
        calls,
        metaclass=abc.ABCMeta,
    )

    class DescribedRational(numbers.Rational):
        """An abstract class whose registry is behind a descriptor."""

    name: str = next(
        name
        for name in ('_abc_impl', '_abc_registry')
        if name in vars(DescribedRational)
    )
    setattr(
        DescribedRational,
        name,
        _RecordedRegistry(vars(DescribedRational)[name], calls),
    )
    calls.clear()
    try:
        assert _remap(_HashRaisingNumber(), 0, 10, 0, 100) == 50
        assert calls == []
    finally:
        del colliding_abstract, DescribedRational
        gc.collect()


def test_exact_digits_reads_no_digits_of_a_pure_decimal(
    pure_decimal: typing.Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count the exact digits without the coefficient (CVF-R12-03).

    The exact pass of the Decimal recovery counted the digits with
    ``as_tuple()``, which builds a tuple of every digit of a number of a
    million digits before the budget turns it away. The count needs only
    the exponent and the position of the leading digit.
    """
    built: list[int] = []
    as_tuple: typing.Any = pure_decimal.Decimal.as_tuple

    def recorded(number: typing.Any) -> typing.Any:
        built.append(len(as_tuple(number).digits))
        return as_tuple(number)

    monkeypatch.setattr(pure_decimal.Decimal, 'as_tuple', recorded)
    long: typing.Any = pure_decimal.Decimal((0, (1,) * 1_000_000, -999_999))
    huge: typing.Any = pure_decimal.Decimal('1E+1000000')
    zero: typing.Any = pure_decimal.Decimal(0)
    count: typing.Any = vars(converters)['_exact_digits']
    expected: int = 2 * (1_000_000 + 999_999 + 2) + 1
    assert count((long, zero, huge, zero, huge)) == expected
    assert built == []


@pytest.mark.parametrize(
    'text',
    ['1', '-0', '0E-7', '1.5E+20', '123.456', '1E-1000000', '9' * 300],
)
def test_exact_digits_of_ordinary_decimals(text: str) -> None:
    """Count the exact digits from the exponent as ``as_tuple()`` gives it."""
    number: decimal.Decimal = decimal.Decimal(text)
    exponent: int = typing.cast(int, number.as_tuple().exponent)
    one: decimal.Decimal = decimal.Decimal(1)
    count: typing.Any = vars(converters)['_exact_digits']
    top: int = max(number.adjusted(), 0)
    bottom: int = min(exponent, 0)
    assert count((number, one)) == 2 * (top - bottom + 2) + 1


@pytest.mark.parametrize('target', ['__float__', '__index__'])
def test_scale_1024_of_a_class_with_a_colliding_key(target: str) -> None:
    """Ask a namespace as Python asks it, a known limit (CVF-FINAL-01).

    ``scale_1024`` asks the namespace of each class of the number whether
    it has ``__float__`` or ``__index__``, and that lookup compares a key
    of a ``str`` subclass with the same hash through the key's ``__eq__``,
    as Python does when it makes the class. Scanning the keys instead cost
    up to 1.4 times on ordinary numbers, so the lookup of 4.2.2 stays. The
    class has neither method, so the number is refused. PyPy stores the
    key as an exact ``str``, so there nothing compares itself.
    """
    calls: list[str] = []
    kind: typing.Any = colliding.make_class('Spam', (), {}, target, calls)
    with pytest.raises(TypeError, match=r'^x must be a number, got <Spam'):
        converters.scale_1024(kind(), 3)
    assert bool(calls) is colliding.has_colliding_key(kind)


class _PlainName(str):
    """A ``str`` subclass with the hash and equality of ``str``."""


def _half(self: object) -> float:
    return 0.5


def _below(self: object, other: object) -> bool:
    return True


def test_scale_1024_of_a_method_under_a_str_subclass_key() -> None:
    """Count a special method stored under a ``str`` subclass key.

    Python installs ``__float__`` by a lookup that finds a key of a plain
    ``str`` subclass, so such a class is a number, as in 4.2.2, where
    ``scale_1024`` gave ``(0.5, 0)``. The scan for the exact name of
    CVF-FINAL-01 passed the key over and refused the number. The keys are
    compared as text with ``str.__eq__`` now (review CVF-R20-02). PyPy
    stores the key as an exact ``str``.
    """
    kind: typing.Any = type(
        'Spam', (), {_PlainName('__float__'): _half, '__le__': _below}
    )
    assert converters.scale_1024(kind(), 3) == (0.5, 0)


class _OwnHashName(str):
    """A ``str`` subclass whose hash is not the hash of its text."""

    def __hash__(self) -> int:
        return str.__hash__(self) + 1


def _float_overflow(self: object) -> float:
    raise OverflowError('too large for a float')


def _large_index(self: object) -> int:
    return 10**400


@pytest.mark.parametrize(
    'name_class', [_OwnHashName, _PlainName], ids=['own hash', 'plain']
)
def test_scale_1024_overflow_with_an_index_key_of_a_str_subclass(
    name_class: type[str],
) -> None:
    """Count an ``__index__`` key only when Python installs it (CVF-R21-03).

    ``float()`` overflows and ``<=`` says the number is not above zero. A
    key with a hash of its own is not found by the lookup with which Python
    installs ``__index__``, so the sign comes from the comparison, as on
    94a56d3. A key of a plain ``str`` subclass is found, and the int tells
    the sign. PyPy stores either key as an exact ``str``, so the test asks
    Python whether the class has ``__index__``.
    """
    kind: typing.Any = type(
        'Spam',
        (),
        {
            '__float__': _float_overflow,
            '__le__': _below,
            name_class('__index__'): _large_index,
        },
    )
    has_index: bool
    try:
        operator.index(kind())
    except TypeError:
        has_index = False
    else:
        has_index = True
    expected: tuple[float, int] = (math.inf if has_index else -math.inf, 2)
    scaled: tuple[object, object] = converters.scale_1024(kind(), 3)
    assert scaled == expected


def test_scale_1024_of_a_class_with_a_key_that_is_no_str() -> None:
    """Pass over a key of a class namespace that is no ``str``.

    CPython keeps such a key, with a warning, and PyPy refuses it, so there
    the class is made without it.
    """
    namespace: dict[typing.Any, object] = {
        '__float__': _half,
        '__le__': _below,
    }
    kind: typing.Any
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        try:
            with_number: typing.Any = {1: None, **namespace}
            kind = type('Spam', (), with_number)
        except TypeError:
            kind = type('Spam', (), namespace)
    assert converters.scale_1024(kind(), 3) == (0.5, 0)


class _HookRecordingMeta(type):
    """A metaclass that records each hook it is asked for, and raises."""

    calls: typing.ClassVar[list[str]] = []

    def __subclasscheck__(cls, subclass: object) -> bool:
        _HookRecordingMeta.calls.append('__subclasscheck__')
        raise RuntimeError('__subclasscheck__ was called')

    def __instancecheck__(cls, instance: object) -> bool:
        _HookRecordingMeta.calls.append('__instancecheck__')
        raise RuntimeError('__instancecheck__ was called')

    def __getattribute__(cls, name: str) -> typing.Any:
        _HookRecordingMeta.calls.append(name)
        return type.__getattribute__(cls, name)

    def __eq__(cls, other: object) -> bool:
        _HookRecordingMeta.calls.append('__eq__')
        raise RuntimeError('__eq__ was called')

    def __hash__(cls) -> int:
        _HookRecordingMeta.calls.append('__hash__')
        raise RuntimeError('__hash__ was called')


def test_type_defines_asks_nothing_of_the_metaclass() -> None:
    """Find special methods without asking the metaclass anything.

    The order and the namespaces are read with the descriptors of
    ``type``, so a metaclass of the caller that records every hook sees
    none of them asked (review R9-ERROR-03).
    """
    counted: typing.Any = _HookRecordingMeta('Counted', (int,), {})
    other: typing.Any = _HookRecordingMeta('Other', (), {'__float__': _half})
    _HookRecordingMeta.calls.clear()
    type_defines: typing.Any = vars(converters)['_type_defines']
    found: list[bool] = [
        type_defines(counted, '__index__'),
        type_defines(counted, '__float__'),
        type_defines(other, '__float__'),
        type_defines(other, '__index__'),
    ]
    assert found == [True, True, True, False]
    assert _HookRecordingMeta.calls == []


@pytest.mark.parametrize(
    'target', ['__hash__', '__eq__', '__getattribute__', '__getattr__']
)
def test_remap_of_a_class_whose_metaclass_has_a_colliding_key(
    target: str,
) -> None:
    """Look the hooks of a metaclass up, a known limit (CVF-FINAL-01).

    The test for the hooks of a metaclass looks each hook up in the
    namespaces of the metaclass, which runs the ``__eq__`` of a ``str``
    subclass key with the same hash, as Python does when it fills the
    slots of the metaclass. Scanning the keys instead cost up to 9% on
    ``remap`` of an ``IntEnum``, so the lookup of 4.2.2 stays. The key
    compares unequal, the value is no number, and ``int()`` refuses it as
    in 4.2.2. PyPy stores the key as an exact ``str``.
    """
    calls: list[str] = []
    meta: typing.Any = colliding.make_class('Meta', (type,), {}, target, calls)
    value: typing.Any = meta('Spam', (), {})()
    # Making the class compares names with the key too, which is no call of
    # this package.
    calls.clear()
    with pytest.raises(TypeError):
        converters.remap(value, 0, 1, 0, 1)
    assert bool(calls) is colliding.has_colliding_key(meta)


class _StopPlain:
    """A number without a numeric base, for the hook below."""

    def __int__(self) -> int:
        return 5

    def __index__(self) -> int:
        return 5


class _StoppingMeta(abc.ABCMeta):
    """Raise ``StopIteration`` when asked about ``_StopPlain``."""

    def __subclasscheck__(cls, subclass: type) -> bool:
        if subclass is _StopPlain:
            raise StopIteration('stop')
        return super().__subclasscheck__(subclass)


class _StoppingReal(metaclass=_StoppingMeta):
    """A class registered with ``numbers.Real`` whose check can stop."""


numbers.Real.register(_StoppingReal)


def test_remap_turns_a_stop_iteration_of_a_hook_into_runtime_error() -> None:
    """Raise ``RuntimeError`` for a hook that raises ``StopIteration``.

    ``remap`` asks every argument whether it is an inexact real, which asks
    the classes registered with ``numbers.Real``. The generator that did so
    turned a ``StopIteration`` into ``RuntimeError``, with the original as
    its cause, and the loop that replaced it does the same.
    """
    with pytest.raises(
        RuntimeError, match='generator raised StopIteration'
    ) as raised:
        value: typing.Any = _StopPlain()
        converters.remap(value, 0, 10, 0, 100)
    assert type(raised.value.__cause__) is StopIteration
    assert str(raised.value.__cause__) == 'stop'


class _ExhaustedFloat(float):
    """A float whose conversion raises ``StopIteration``."""

    def __float__(self) -> float:
        raise StopIteration('exhausted')


def test_remap_lets_a_stop_iteration_of_a_conversion_through() -> None:
    """Raise the ``StopIteration`` of ``__float__`` as it is.

    Only the check of the arguments ran in a generator, so only a
    ``StopIteration`` from that check became ``RuntimeError``. The
    arithmetic that follows raises what the conversion raises.
    """
    value: typing.Any = _ExhaustedFloat(0.5)
    with pytest.raises(StopIteration, match='exhausted'):
        converters.remap(value, 0, 1, 0, 100)
