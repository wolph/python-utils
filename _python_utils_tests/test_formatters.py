"""Tests for the formatting helpers in ``python_utils.formatters``."""

import datetime
import sys
import types
import typing
from zoneinfo import ZoneInfo, available_timezones

import pytest

from _python_utils_tests import int_digits
from python_utils import formatters

#: Untyped handles for calls with arguments outside the annotations.
_camel_to_underscore: typing.Any = formatters.camel_to_underscore
_apply_recursive: typing.Any = formatters.apply_recursive


@pytest.mark.parametrize(
    ('days', 'expected'),
    [
        (30, '1 month ago'),
        (35, '1 month and 5 days ago'),
        (60, '2 months ago'),
        (365, '1 year ago'),
        (730, '2 years ago'),
    ],
)
def test_timesince_units_do_not_overlap(days: int, expected: str) -> None:
    """Take the weeks and days from what the larger units left over."""
    delta: datetime.timedelta = datetime.timedelta(days=days)
    assert formatters.timesince(delta) == expected


@pytest.mark.parametrize(
    ('delta', 'expected'),
    [
        (datetime.timedelta(seconds=-1), '1 second ago'),
        (datetime.timedelta(seconds=-61), '1 minute and 1 second ago'),
        (datetime.timedelta(days=-400), '1 year and 1 month ago'),
    ],
)
def test_timesince_negative_timedelta(
    delta: datetime.timedelta, expected: str
) -> None:
    """Describe a negative timedelta by its size, like a datetime."""
    assert formatters.timesince(delta) == expected


@pytest.mark.parametrize(
    'timezone',
    [
        datetime.timezone.utc,
        datetime.timezone(datetime.timedelta(hours=5, minutes=30)),
    ],
)
def test_timesince_aware_datetime(timezone: datetime.timezone) -> None:
    """Compare a timezone-aware datetime with an aware current time."""
    # Only the two largest units are shown, so the time this test takes
    # cannot change the result.
    age: datetime.timedelta = datetime.timedelta(hours=1, minutes=30)
    moment: datetime.datetime = datetime.datetime.now(timezone) - age
    assert formatters.timesince(moment) == '1 hour and 30 minutes ago'


class _UnknownOffset(datetime.tzinfo):
    """A timezone that does not know its UTC offset, as ``tzinfo`` allows."""

    def utcoffset(self, dt: datetime.datetime | None) -> None:
        """Report the offset as unknown."""
        return

    def dst(self, dt: datetime.datetime | None) -> None:
        """Report the daylight saving offset as unknown."""
        return

    def tzname(self, dt: datetime.datetime | None) -> str:
        """Name the timezone."""
        return 'unknown'

    def fromutc(self, dt: datetime.datetime) -> datetime.datetime:
        """Use the UTC wall clock as the local one."""
        return dt.replace(tzinfo=self)


class _OwnOffsetDateTime(datetime.datetime):
    """A datetime subclass that reports an offset its tzinfo does not know."""

    def utcoffset(self) -> datetime.timedelta:
        """Report a fixed offset of three hours."""
        return datetime.timedelta(hours=3)


def test_timesince_datetime_subclass_with_own_offset() -> None:
    """Subtract a subclass with its own offset the way a datetime does."""
    age: datetime.timedelta = datetime.timedelta(hours=1, minutes=30)
    moment: datetime.datetime = _OwnOffsetDateTime.now(_UnknownOffset()) - age
    assert formatters.timesince(moment) == '1 hour and 30 minutes ago'


class _ClockChange(datetime.tzinfo):
    """A zone that sets its clock back an hour at 2026-10-25 01:00 UTC.

    One instance serves both sides of the change, as a ``dateutil`` zone
    does, so two datetimes in it share their tzinfo.
    """

    _CHANGE_UTC: datetime.datetime = datetime.datetime(2026, 10, 25, 1)
    _CHANGE_WALL: datetime.datetime = datetime.datetime(2026, 10, 25, 2)

    def utcoffset(self, dt: datetime.datetime | None) -> datetime.timedelta:
        """Report two hours before the change and one hour after it."""
        if dt is None or dt.replace(tzinfo=None) < self._CHANGE_WALL:
            return datetime.timedelta(hours=2)
        return datetime.timedelta(hours=1)

    def dst(self, dt: datetime.datetime | None) -> datetime.timedelta:
        """Report the daylight saving part of the offset."""
        return self.utcoffset(dt) - datetime.timedelta(hours=1)

    def tzname(self, dt: datetime.datetime | None) -> str:
        """Name the timezone."""
        return 'clock change'

    def fromutc(self, dt: datetime.datetime) -> datetime.datetime:
        """Convert from UTC by the offset in force at that instant."""
        if dt.replace(tzinfo=None) < self._CHANGE_UTC:
            return dt + datetime.timedelta(hours=2)
        return dt + datetime.timedelta(hours=1)


def test_timesince_counts_elapsed_time_across_dst_in_any_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count a clock change for a tzinfo that is not a ``ZoneInfo``."""
    zone = _ClockChange()
    # 23:00 at +02:00 is 21:00 UTC, six hours before the frozen current time.
    moment = datetime.datetime(2026, 10, 24, 23, tzinfo=zone)
    current = datetime.datetime(2026, 10, 25, 3, tzinfo=datetime.timezone.utc)

    class FrozenDateTime(datetime.datetime):
        """Return the chosen instant as the current time."""

        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> 'FrozenDateTime':
            """Keep the same instant while returning the requested timezone."""
            return cls.fromtimestamp(current.timestamp(), tz)

    monkeypatch.setattr(
        formatters,
        'datetime',
        types.SimpleNamespace(
            datetime=FrozenDateTime,
            timedelta=datetime.timedelta,
            timezone=datetime.timezone,
        ),
    )
    assert formatters.timesince(moment) == '6 hours ago'


class _LookAlike:
    """Not a datetime, but subtracts from one, as ``arrow.Arrow`` does."""

    def __init__(self, moment: datetime.datetime) -> None:
        """Wrap an aware datetime."""
        self.moment: datetime.datetime = moment
        self.tzinfo: datetime.tzinfo | None = moment.tzinfo

    def __rsub__(self, other: datetime.datetime) -> datetime.timedelta:
        """Subtract the wrapped datetime from ``other``."""
        return other - self.moment


def test_timesince_datetime_look_alike() -> None:
    """Let an object that is not a datetime do its own subtraction."""
    age: datetime.timedelta = datetime.timedelta(hours=1, minutes=30)
    # Not one of the documented types, so typed as Any like the date test.
    moment: typing.Any = _LookAlike(
        datetime.datetime.now(datetime.timezone.utc) - age
    )
    assert formatters.timesince(moment) == '1 hour and 30 minutes ago'


@pytest.mark.parametrize(
    ('moment', 'current'),
    [
        (
            datetime.datetime(2026, 11, 1, 1, 30, fold=0),
            datetime.datetime(2026, 11, 1, 1, 30, fold=1),
        ),
        (
            datetime.datetime(2026, 11, 1, 1, 30, fold=1),
            datetime.datetime(2026, 11, 1, 1, 30, fold=0),
        ),
        (
            datetime.datetime(2026, 3, 8, 1, 30),
            datetime.datetime(2026, 3, 8, 3, 30),
        ),
        (
            datetime.datetime(2026, 3, 8, 3, 30),
            datetime.datetime(2026, 3, 8, 1, 30),
        ),
    ],
    ids=['fall-back-past', 'fall-back-future', 'spring-past', 'spring-future'],
)
@pytest.mark.skipif(
    'America/New_York' not in available_timezones(),
    reason='IANA timezone data is not available',
)
def test_timesince_counts_elapsed_time_across_dst(
    moment: datetime.datetime,
    current: datetime.datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count elapsed time when both datetimes share a changing UTC offset."""
    timezone = ZoneInfo('America/New_York')
    current = current.replace(tzinfo=timezone)
    moment = moment.replace(tzinfo=timezone)

    class FrozenDateTime(datetime.datetime):
        """Return the chosen instant as the current time."""

        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> 'FrozenDateTime':
            """Keep the same instant while returning the requested timezone."""
            return cls.fromtimestamp(current.timestamp(), tz)

    monkeypatch.setattr(
        formatters,
        'datetime',
        types.SimpleNamespace(
            datetime=FrozenDateTime,
            timedelta=datetime.timedelta,
            timezone=datetime.timezone,
        ),
    )
    assert formatters.timesince(moment) == '1 hour ago'


class _ElapsedRsub(datetime.datetime):
    """A subclass whose own subtraction counts elapsed time, as in pandas."""

    def __rsub__(self, other: datetime.datetime) -> datetime.timedelta:
        """Subtract by UTC timestamp, so a DST change is counted."""
        seconds: float = other.timestamp() - datetime.datetime.timestamp(self)
        return datetime.timedelta(seconds=seconds)


@pytest.mark.skipif(
    'America/New_York' not in available_timezones(),
    reason='IANA timezone data is not available',
)
def test_timesince_subclass_subtraction_counts_dst_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Leave a subclass that counts elapsed time itself to count it once."""
    timezone = ZoneInfo('America/New_York')
    current = datetime.datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=timezone)
    moment = _ElapsedRsub(2026, 11, 1, 1, 30, fold=0, tzinfo=timezone)

    def frozen_now(tz: datetime.tzinfo | None = None) -> datetime.datetime:
        """Return the chosen instant as a plain datetime, like the clock."""
        return datetime.datetime.fromtimestamp(current.timestamp(), tz)

    monkeypatch.setattr(
        formatters,
        'datetime',
        types.SimpleNamespace(
            datetime=types.SimpleNamespace(now=frozen_now),
            timedelta=datetime.timedelta,
            timezone=datetime.timezone,
        ),
    )
    assert formatters.timesince(moment) == '1 hour ago'


@pytest.mark.parametrize(
    ('moment', 'expected'),
    [
        (
            datetime.datetime.min.replace(
                tzinfo=datetime.timezone(datetime.timedelta(hours=1))
            ),
            '2000 years and 3 months ago',
        ),
        (
            datetime.datetime.max.replace(
                tzinfo=datetime.timezone(datetime.timedelta(hours=-1))
            ),
            '8005 years and 3 months ago',
        ),
    ],
    ids=['min-positive-offset', 'max-negative-offset'],
)
def test_timesince_aware_datetime_boundaries(
    moment: datetime.datetime,
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accept aware inputs whose corresponding UTC date is out of range."""
    current = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)

    class FrozenDateTime(datetime.datetime):
        """Return the chosen instant as the current time."""

        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> 'FrozenDateTime':
            """Keep the same instant while returning the requested timezone."""
            return cls.fromtimestamp(current.timestamp(), tz)

    monkeypatch.setattr(
        formatters,
        'datetime',
        types.SimpleNamespace(
            datetime=FrozenDateTime,
            timedelta=datetime.timedelta,
            timezone=datetime.timezone,
        ),
    )
    assert formatters.timesince(moment) == expected


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('SPAM_EGGS', 'spam_eggs'),
        ('HTTP_OK', 'http_ok'),
        ('MAX_SIZE_LIMIT', 'max_size_limit'),
        ('HTML5Parser', 'html5_parser'),
        ('toUTF8String', 'to_utf8_string'),
        ('ABCD_e', 'abcd_e'),
    ],
)
def test_camel_to_underscore_keeps_acronyms_whole(
    name: str, expected: str
) -> None:
    """Leave an acronym whole when an underscore or a digit follows it."""
    assert formatters.camel_to_underscore(name) == expected


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('ABc', 'a_bc'),
        ('ABCd', 'ab_cd'),
        ('IPad', 'i_pad'),
        ('AName', 'a_name'),
        ('__ABc__', '__a_bc__'),
        ('XMLParser', 'xml_parser'),
    ],
)
def test_camel_to_underscore_splits_short_acronym_boundary(
    name: str, expected: str
) -> None:
    """Keep the final capital with the word following even a short acronym."""
    assert formatters.camel_to_underscore(name) == expected


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('IDs', 'ids'),
        ('URLs', 'urls'),
        ('UserIDs', 'user_ids'),
        ('GetURLs', 'get_urls'),
        ('IDsAndNames', 'ids_and_names'),
        ('PDFs_v2', 'pdfs_v2'),
        ('ISpam', 'i_spam'),
        ('IPsec', 'i_psec'),
    ],
)
def test_camel_to_underscore_keeps_plural_acronyms_whole(
    name: str, expected: str
) -> None:
    """Keep a plural ``s`` that ends a word with the acronym before it."""
    assert formatters.camel_to_underscore(name) == expected


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        ('\u039f\u03a3', '\u03bf\u03c2'),
        ('\u039f\u0394\u039f\u03a3', '\u03bf\u03b4\u03bf\u03c2'),
        ('\u039f\u03a3Value', '\u03bf\u03c2_value'),
        ('\u039f\u03a3_\u03a3', '\u03bf\u03c2_\u03c3'),
        ('\u03a3\u039f\u03a3', '\u03c3\u03bf\u03c2'),
        ('\u03a3', '\u03c3'),
        ('\u039f\u03a3\u0391', '\u03bf\u03c3\u03b1'),
        ('\u0130Value', 'i\u0307_value'),
    ],
)
def test_camel_to_underscore_preserves_unicode_casing_context(
    name: str, expected: str
) -> None:
    """Lowercase whole words so final sigma keeps its casing context."""
    assert formatters.camel_to_underscore(name) == expected


def test_camel_to_underscore_non_ascii_uppercase_after_lowercase() -> None:
    """Split a non-ASCII name at an uppercase letter after a lowercase one."""
    assert formatters.camel_to_underscore('\u00e9A') == '\u00e9_a'
    assert formatters.camel_to_underscore('\u00e9Ab') == '\u00e9_ab'


class _DictSubclass(dict[str, str]):
    """A ``dict`` subclass to nest inside a list."""


def test_apply_recursive_dict_subclass_values() -> None:
    """Convert the keys of a ``dict`` subclass, alone and inside a list."""
    alone: dict[str, _DictSubclass] = {'a': _DictSubclass(b='x')}
    assert formatters.apply_recursive(str.upper, alone) == {'A': {'B': 'x'}}
    listed: dict[str, list[_DictSubclass]] = {'a': [_DictSubclass(b='x')]}
    assert formatters.apply_recursive(str.upper, listed) == {'A': [{'B': 'x'}]}


def test_timesince_date_raises_type_error() -> None:
    """Keep raising ``TypeError`` for a date, which has no time."""
    today: typing.Any = datetime.date.today()
    with pytest.raises(TypeError):
        formatters.timesince(today)


@pytest.mark.parametrize(
    ('name', 'type_name'),
    [
        (b'SpamEggs', 'bytes'),
        (['Ab'], 'list'),
        (('A', 'b'), 'tuple'),
        (1, 'int'),
        (None, 'NoneType'),
    ],
)
def test_camel_to_underscore_rejects_non_string(
    name: object, type_name: str
) -> None:
    """Raise ``TypeError`` for a name that is not a ``str`` (C18d)."""
    with pytest.raises(TypeError, match=f'^expected str, got {type_name}$'):
        _camel_to_underscore(name)


@pytest.mark.parametrize('key', [1, b'Ab', ('A', 'b')])
def test_apply_recursive_rejects_non_string_key(key: object) -> None:
    """Pass the ``TypeError`` of a non-string key on to the caller (C18d)."""
    with pytest.raises(TypeError, match=r'^expected str, got '):
        _apply_recursive(formatters.camel_to_underscore, {key: 'a'})


def test_apply_recursive_passes_kwargs_to_function() -> None:
    """Call the function with the extra keyword arguments (C18c)."""

    def suffixed(key: str, extra: int | None = None) -> str:
        return f'{key}{extra}'

    assert formatters.apply_recursive(
        suffixed, {'AbC': {'dE': 1}}, extra=5
    ) == {'AbC5': {'dE5': 1}}
    assert formatters.apply_recursive(suffixed, {'AbC': 1}) == {'AbCNone': 1}


def _same(key: object) -> str:
    """Convert every key to one name."""
    return 'same'


@pytest.mark.parametrize('limit', int_digits.LIMITS, ids=int_digits.LIMIT_IDS)
def test_apply_recursive_colliding_keys_beyond_the_int_digit_limit(
    limit: int,
) -> None:
    """Name colliding keys that CPython cannot write (R10, R3-06).

    Writing an int of more than ``sys.get_int_max_str_digits()`` digits
    raises a ``ValueError`` of its own, which took the place of the message
    about the keys. Without the limit, as on CPython before 3.10.7, the keys
    are written in full. An item of a tuple is labelled only when it fits
    the 200 characters of the label, which an int of 5001 digits never does
    (R9-ERROR-01).
    """
    huge: int = 10**5000
    with int_digits.int_digit_limit(limit) as limited:
        first: str
        second: str
        listed: str
        if limited:
            first = second = f'<int of {huge.bit_length()} bits>'
        else:
            first, second = repr(huge), repr(huge + 1)

        listed = '(...)'

        with pytest.raises(ValueError) as exc_info:
            _apply_recursive(_same, {huge: 1, huge + 1: 2})

        assert str(exc_info.value) == (
            f"keys {first} and {second} both convert to 'same'"
        )

        with pytest.raises(ValueError) as exc_info:
            _apply_recursive(_same, {(huge,): 1, 'b': 2})

        assert str(exc_info.value) == (
            f"keys {listed} and 'b' both convert to 'same'"
        )


class _UnshowableKey:
    """A key whose ``repr`` raises an error that is no ``ValueError``."""

    def __repr__(self) -> str:
        raise RecursionError('no text for this key')


def test_apply_recursive_colliding_keys_that_cannot_be_shown() -> None:
    """Raise the collision error for keys without text (CVF-R7-02).

    Writing a key for the message raised an error of its own, which took
    the place of the ``ValueError`` about the keys. The key is labelled by
    its type, without its ``repr`` (R9-ERROR-01).
    """
    with pytest.raises(ValueError) as exc_info:
        _apply_recursive(_same, {_UnshowableKey(): 1, 'b': 2})

    assert str(exc_info.value) == (
        "keys <_UnshowableKey object> and 'b' both convert to 'same'"
    )


def test_apply_recursive_rejects_colliding_keys() -> None:
    """Raise ``ValueError`` when two keys convert to one name (C18a)."""
    with pytest.raises(ValueError) as exc_info:
        formatters.apply_recursive(
            formatters.camel_to_underscore, {'AbC': 1, 'ab_c': 2}
        )

    assert str(exc_info.value) == (
        "keys 'AbC' and 'ab_c' both convert to 'ab_c'"
    )

    with pytest.raises(ValueError, match=r"keys 'BcD' and 'bc_d' both"):
        formatters.apply_recursive(
            formatters.camel_to_underscore, {'a': {'BcD': 1, 'bc_d': 2}}
        )


def test_apply_recursive_same_name_in_different_dicts() -> None:
    """Keep equal converted names that live in different dicts (C18a)."""
    assert formatters.apply_recursive(
        formatters.camel_to_underscore, {'AbC': {'AbC': 1}, 'x': {'ab_c': 2}}
    ) == {'ab_c': {'ab_c': 1}, 'x': {'ab_c': 2}}


def test_apply_recursive_returns_other_data_as_is() -> None:
    """Return data that is not a dict untouched, as 4.2.2 did."""
    data: list[dict[str, int]] = [{'AbC': 1}]
    assert _apply_recursive(formatters.camel_to_underscore, data) is data


def test_apply_recursive_walks_lists_and_tuples() -> None:
    """Convert dicts inside a ``list`` or ``tuple`` value (C18b)."""
    data: dict[str, typing.Any] = {
        'A': [{'BcD': 1}],
        'B': ({'CdE': 2}, 'KeptValue'),
        'C': [[({'DeF': 3},)]],
    }
    result = formatters.apply_recursive(formatters.camel_to_underscore, data)
    assert result == {
        'a': [{'bc_d': 1}],
        'b': ({'cd_e': 2}, 'KeptValue'),
        'c': [[({'de_f': 3},)]],
    }
    assert result is not None
    assert type(result['a']) is list
    assert type(result['b']) is tuple
    # The input is not modified.
    assert data['A'] == [{'BcD': 1}]


def test_apply_recursive_converts_every_reference_to_a_dict() -> None:
    """Convert a dict that is referred to twice once per reference (R3-03).

    4.2.2 called the function for the keys of a shared dict once per
    reference and returned independent dicts.
    """
    calls: list[str] = []

    def record(key: str) -> str:
        calls.append(key)
        return key.lower()

    shared: dict[str, int] = {'AbC': 1}
    result = formatters.apply_recursive(record, {'X': shared, 'Y': shared})

    assert calls == ['X', 'AbC', 'Y', 'AbC']
    assert result is not None
    first: dict[str, int] = result['x']
    second: dict[str, int] = result['y']
    assert first == second
    assert first is not second
    # The children are independent: changing one leaves the other alone.
    first['abc'] = 2
    assert second == {'abc': 1}
    # The input is not modified.
    assert shared == {'AbC': 1}


def test_apply_recursive_shared_dict_matches_4_2_2() -> None:
    """Return a new dict per reference, as 4.2.2 did (R3-03)."""
    shared: dict[str, int] = {'AbC': 1}
    data: dict[str, typing.Any] = {'X': shared, 'Y': [shared], 'Z': shared}

    first = formatters.apply_recursive(formatters.camel_to_underscore, data)
    second = formatters.apply_recursive(formatters.camel_to_underscore, data)

    assert (
        first
        == second
        == {
            'x': {'ab_c': 1},
            'y': [{'ab_c': 1}],
            'z': {'ab_c': 1},
        }
    )
    assert first is not None
    assert second is not None
    assert first['x'] is not first['y'][0]
    assert first['x'] is not first['z']
    assert first['x'] is not second['x']
    assert first['x'] is not shared


@pytest.mark.parametrize('kind', [list, tuple], ids=['list', 'tuple'])
def test_apply_recursive_shared_sequence_is_converted_once(
    kind: type[typing.Any],
) -> None:
    """Convert a list or tuple that is referred to twice once (B19, CVF-03).

    4.2.2 returned lists and tuples unchanged, so every reference shared
    one object. The converted one is shared the same way, and ``function``
    sees the keys inside it once.
    """
    calls: list[str] = []

    def record(key: str) -> str:
        calls.append(key)
        return key.lower()

    shared: typing.Any = kind([{'AbC': 1}])
    result = formatters.apply_recursive(record, {'X': shared, 'Y': shared})

    assert calls == ['X', 'AbC', 'Y']
    assert result is not None
    assert result['x'] == kind([{'abc': 1}])
    assert result['x'] is result['y']
    assert result['x'] is not shared
    assert shared == kind([{'AbC': 1}])


class _CallLimitError(Exception):
    """Raised by a callback that was called more often than allowed."""


def _bounded(limit: int) -> typing.Callable[[str], str]:
    """Return ``camel_to_underscore`` that refuses call ``limit + 1``.

    A walk that is no longer linear then fails at once instead of running
    for hours.
    """
    calls: list[str] = []

    def convert(key: str) -> str:
        calls.append(key)
        if len(calls) > limit:
            raise _CallLimitError(f'more than {limit} calls')
        return formatters.camel_to_underscore(key)

    return convert


def test_apply_recursive_list_shared_at_every_level_is_linear() -> None:
    """Walk a list that is shared at every level once per level (B19).

    Without sharing the result, a list that holds the next level twice
    would cost twice as much per level: 2**40 walks for 40 levels.
    """
    level: list[typing.Any] = [{'AbC': 1}]
    for _ in range(40):
        level = [level, level]

    result = formatters.apply_recursive(_bounded(10_000), {'Top': level})

    assert result is not None
    top: list[typing.Any] = result['top']
    assert top[0] is top[1]


def test_apply_recursive_dicts_shared_under_a_list_are_linear() -> None:
    """Convert every dict below a list once per call (B19, CVF-02).

    Each level of the data holds the next level twice, so a walk per
    reference would call the function more than 2**30 times. Below a list
    every dict is converted once, about 60 calls for 31 dicts.
    """
    leaf: dict[str, typing.Any] = {'Value': 1}
    for _ in range(30):
        leaf = {'Left': leaf, 'Right': leaf}

    result = formatters.apply_recursive(_bounded(10_000), {'Top': [leaf]})

    assert result is not None
    level: dict[str, typing.Any] = result['top'][0]
    for _ in range(30):
        assert level['left'] is level['right']
        level = level['left']
    assert level == {'value': 1}


def test_apply_recursive_dict_shared_through_lists_is_converted_once() -> None:
    """Share one result for a dict reached through two lists (B19, CVF-03).

    The function sees the keys of the shared dict once, and both lists
    hold the same converted dict. A reference through dicts alone still
    gets its own copy, as in 4.2.2.
    """
    calls: list[str] = []

    def record(key: str) -> str:
        calls.append(key)
        return key.lower()

    shared: dict[str, typing.Any] = {'AbC': {'DeF': 1}}
    result = formatters.apply_recursive(
        record, {'X': [shared], 'Y': (shared,), 'Z': shared}
    )

    assert calls == ['X', 'AbC', 'DeF', 'Y', 'Z', 'AbC', 'DeF']
    assert result is not None
    assert result['x'][0] is result['y'][0]
    assert result['x'][0]['abc'] is result['y'][0]['abc']
    assert result['z'] == result['x'][0] == {'abc': {'def': 1}}
    assert result['z'] is not result['x'][0]
    assert shared == {'AbC': {'DeF': 1}}


def test_apply_recursive_equal_sequences_stay_separate() -> None:
    """Share a conversion by identity and never by equality (C18b, R2)."""
    result = formatters.apply_recursive(
        formatters.camel_to_underscore, {'X': [{'AbC': 1}], 'Y': [{'AbC': 1}]}
    )

    assert result is not None
    assert result['x'] == result['y'] == [{'ab_c': 1}]
    assert result['x'] is not result['y']


def _apply_untraced(data: dict[str, typing.Any]) -> typing.Any:
    """Run ``apply_recursive`` on ``data`` without a trace function.

    A ``RecursionError`` raised inside a trace function written in Python
    makes the interpreter drop it, and the tracer has already recorded
    arcs from the frames it lost. On PyPy that is the tracer of coverage.
    Tracing is paused and put back in this one frame, so the tracer sees
    a call and a return that match, and the error comes from the walk and
    not from the tracer. With ``sys.monitoring`` there is no trace
    function and nothing changes.
    """
    tracer: typing.Any = sys.gettrace()
    sys.settrace(None)
    try:
        return formatters.apply_recursive(formatters.camel_to_underscore, data)
    finally:
        sys.settrace(tracer)


def test_apply_recursive_cyclic_sequence_ends_in_recursion_error() -> None:
    """Keep the documented ``RecursionError`` for a cycle (C18b, R2)."""
    cycle: list[typing.Any] = [{'AbC': 1}]
    cycle.append(cycle)
    with pytest.raises(RecursionError):
        _apply_untraced({'A': cycle})

    scope: dict[str, typing.Any] = {}
    scope['Self'] = (scope,)
    with pytest.raises(RecursionError):
        _apply_untraced(scope)


def test_apply_recursive_walks_the_items_a_list_had() -> None:
    """Walk the items of a list as they were when its walk began (CVF-R6-03).

    A function that appends a new dict to the list for every key it sees
    would otherwise keep the walk going without end, because every new
    dict has an identity of its own. The function is bounded, so such a
    walk fails at once.
    """
    items: list[dict[str, int]] = [{'Child': 1}]
    convert: typing.Callable[[str], str] = _bounded(10)
    calls: list[str] = []

    def grow(key: str) -> str:
        calls.append(key)
        if key == 'Child':
            items.append({'Child': 1})
        return convert(key)

    result = formatters.apply_recursive(grow, {'Root': items})

    assert result == {'root': [{'child': 1}]}
    assert calls == ['Root', 'Child']
    assert len(items) == 2


def _dict_chain(levels: int) -> dict[str, typing.Any]:
    """Nest ``levels`` dicts in each other, one key per level."""
    chain: dict[str, typing.Any] = {'LeafKey': 1}
    for _ in range(levels):
        chain = {'NextLevel': chain}
    return chain


def test_apply_recursive_dict_chain_uses_one_frame_per_level() -> None:
    """Convert a chain of dicts half as deep as the recursion limit (CVF-04).

    4.2.2 converted such a chain with one frame per level on CPython 3.12.
    A walk that spends two frames per level runs out at this depth.
    """
    levels: int = sys.getrecursionlimit() // 2
    result: typing.Any = formatters.apply_recursive(
        formatters.camel_to_underscore, _dict_chain(levels)
    )

    for _ in range(levels):
        result = result['next_level']
    assert result == {'leaf_key': 1}


def test_apply_recursive_dict_that_contains_itself() -> None:
    """Keep the documented ``RecursionError`` for a dict cycle (CVF-04)."""
    scope: dict[str, typing.Any] = {'AbC': 1}
    scope['Self'] = scope
    with pytest.raises(RecursionError):
        _apply_untraced(scope)


class _Pair(typing.NamedTuple):
    """A tuple subclass whose constructor takes named fields."""

    first: dict[str, int]
    second: int


class _Items(list[typing.Any]):
    """A list subclass."""


def test_apply_recursive_leaves_sequence_subclasses_untouched() -> None:
    """Return a ``list`` or ``tuple`` subclass as it is (C18b)."""
    pair: _Pair = _Pair({'AbC': 1}, 2)
    items: _Items = _Items([{'AbC': 1}])
    result = formatters.apply_recursive(
        formatters.camel_to_underscore, {'P': pair, 'I': items}
    )
    assert result is not None
    assert result['p'] is pair
    assert result['i'] is items
    assert result == {'p': ({'AbC': 1}, 2), 'i': [{'AbC': 1}]}


def test_apply_recursive_mapping_types() -> None:
    """Return a dict subclass as a ``dict`` and other mappings as is."""
    import collections

    ordered: collections.OrderedDict[str, int] = collections.OrderedDict(AbC=1)
    proxy: types.MappingProxyType[str, int] = types.MappingProxyType(
        {'AbC': 1}
    )
    result = formatters.apply_recursive(
        formatters.camel_to_underscore, {'O': [ordered], 'P': [proxy]}
    )
    assert result is not None
    assert type(result['o'][0]) is dict
    assert result['o'] == [{'ab_c': 1}]
    assert result['p'][0] is proxy
    assert (
        type(
            formatters.apply_recursive(formatters.camel_to_underscore, ordered)
        )
        is dict
    )


@pytest.mark.parametrize(
    ('days', 'expected'),
    [
        (329, '10 months and 4 weeks ago'),
        (330, '11 months ago'),
        (359, '11 months and 4 weeks ago'),
        (360, '11 months and 4 weeks ago'),
        (364, '11 months and 4 weeks ago'),
        (365, '1 year ago'),
        (365 + 360, '1 year and 11 months ago'),
        (-360, '11 months and 4 weeks ago'),
    ],
)
def test_timesince_caps_months_inside_a_year(days: int, expected: str) -> None:
    """Never report twelve months for less than a year (C18e)."""
    delta: datetime.timedelta = datetime.timedelta(days=days)
    assert formatters.timesince(delta) == expected


class _HashedOnce(str):
    """Text that can be hashed once: the second hash raises."""

    hashes: int = 0

    def __hash__(self) -> int:
        self.hashes += 1
        if self.hashes > 1:
            raise RuntimeError('hashed twice')
        return hash('same')


def test_apply_recursive_names_a_collision_from_one_lookup() -> None:
    """Find the colliding key and its source in one lookup (CVF-R10-02).

    The collision was found with ``name in output`` and its source read
    with ``sources[name]``, a second hash of the converted key that could
    raise in place of the ``ValueError`` of C18a.
    """
    names: dict[str, str] = {'a': 'same', 'b': _HashedOnce('same')}

    def convert(key: str) -> str:
        return names[key]

    with pytest.raises(
        ValueError, match=r"^keys 'a' and 'b' both convert to 'same'$"
    ):
        formatters.apply_recursive(convert, {'a': 1, 'b': 2})


def test_apply_recursive_hashes_a_new_key_once() -> None:
    """Hash a converted key once when it collides with nothing (CVF-R11-02).

    The collision check hashed every key in a dict of sources and then
    again in the result. The dict comprehension of 4.2.2 hashed it once.
    """
    name: _HashedOnce = _HashedOnce('same')

    def convert(key: str) -> str:
        return name

    # Comparing the result with a dict would hash the key again on PyPy.
    result: typing.Any = formatters.apply_recursive(convert, {'a': 1})
    assert list(result.items()) == [(name, 1)]


class _TwiceItems(dict[str, int]):
    """A dict whose ``items`` gives the same key twice."""

    def items(self) -> typing.Any:
        return iter([('a', 1), ('a', 2)])


def test_apply_recursive_counts_a_key_given_twice() -> None:
    """Report a key that ``items`` gives twice (CVF-R11-02).

    The collision check compared the source keys by identity, so the same
    key given twice overwrote its first value without an error, as in
    4.2.2, where C18a asks for a ``ValueError``.
    """
    with pytest.raises(
        ValueError, match=r"^keys 'a' and 'a' both convert to 'a'$"
    ):
        formatters.apply_recursive(str.lower, _TwiceItems(a=0))


def test_apply_recursive_names_a_collision_among_equal_values() -> None:
    """Name the first key when earlier keys share the same value object."""
    with pytest.raises(
        ValueError, match=r"^keys 'A' and 'a' both convert to 'a'$"
    ):
        formatters.apply_recursive(str.lower, {'A': 1, 'B': 1, 'a': 1})


def test_apply_recursive_collision_whose_first_key_is_unknown() -> None:
    """Report a collision whose first key cannot be told without its code.

    The converted keys are numbers, which can only be matched with their
    own comparison, and the earlier keys share one value object.
    """
    numbers: dict[str, float] = {'a': 1, 'b': 2, 'c': 1.0}

    def convert(key: str) -> typing.Any:
        return numbers[key]

    with pytest.raises(
        ValueError,
        match=r"^key 'c' converts to 1\.0, as an earlier key does$",
    ):
        formatters.apply_recursive(convert, {'a': None, 'b': None, 'c': None})


class _Alias(str):
    """Text that hashes and compares as ``'a'``, whatever it holds."""

    def __hash__(self) -> int:
        return hash('a')

    def __eq__(self, other: object) -> bool:
        return str.__eq__('a', other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)


#: Whether ``_LateAlias`` compares equal to ``'b'`` yet.
_LATE_ALIAS_EQUAL: list[bool] = []


class _LateAlias(str):
    """Text that hashes as ``'b'`` and compares equal to it once enabled."""

    def __hash__(self) -> int:
        return hash('b')

    def __eq__(self, other: object) -> bool:
        return bool(_LATE_ALIAS_EQUAL) and str.__eq__('b', other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)


def test_apply_recursive_collision_with_a_key_of_other_text() -> None:
    """Name no key that is told only by equal text (CVF-R12-04).

    ``_Alias('b')`` collides with ``'a'`` in the dict, but holds the text
    ``'b'``, so equal text named the key ``second``, which did not collide.
    A converted key that is no plain ``str`` cannot be told by its text,
    and the generic message is used.

    The other way round, a plain ``'b'`` collides with an earlier key of a
    str subclass that compares equal to it, while ``second`` holds the
    text ``'b'`` as well (CVF-R13-03). Where an earlier key that shares the
    value is no plain ``str``, the generic message is used too.
    """
    names: dict[str, str] = {'first': 'a', 'second': 'b', 'third': _Alias('b')}

    def convert(key: str) -> str:
        return names[key]

    with pytest.raises(
        ValueError,
        match=r"^key 'third' converts to 'b', as an earlier key does$",
    ):
        formatters.apply_recursive(
            convert, {'first': None, 'second': None, 'third': None}
        )

    late: dict[str, str] = {
        'first': _LateAlias('spam'),
        'second': 'b',
        'third': 'b',
    }

    def convert_late(key: str) -> str:
        if key == 'third':
            _LATE_ALIAS_EQUAL.append(True)
        return late[key]

    _LATE_ALIAS_EQUAL.clear()
    with pytest.raises(
        ValueError,
        match=r"^key 'third' converts to 'b', as an earlier key does$",
    ):
        formatters.apply_recursive(
            convert_late, {'first': None, 'second': None, 'third': None}
        )
