"""
This module provides utility functions for handling time-related operations.

Functions::

    timedelta_to_seconds: Convert a timedelta to seconds (microseconds as
        fraction).
    delta_to_seconds: Convert a timedelta or numeric interval to seconds.
    delta_to_seconds_or_none: Convert a timedelta to seconds or return None.
    format_time: Format a timestamp (timedelta, datetime, or seconds).
    timeout_generator: Generate items from an iterable until a timeout.
    aio_timeout_generator: Async generate items from an iterable until a
        timeout.
    aio_generator_timeout_detector: Detect if an async generator has stalled.
    aio_generator_timeout_detector_decorator: Decorator for the detector.
"""

# pyright: reportUnnecessaryIsInstance=false
import collections.abc
import contextlib
import datetime
import functools
import itertools
import math
import sys
import time
import typing

from python_utils import _aliases, _durations, _special, exceptions

if typing.TYPE_CHECKING:
    # Imported at run time only where they are used, so that importing
    # `python_utils.time` stays free of `asyncio`.
    import asyncio

#: Item type produced by the time/timeout generators.
_T = typing.TypeVar('_T')
#: Parameter specification for the timeout-detector decorator's target.
_P = typing.ParamSpec('_P')


#: The longest sleep that is slept in full, in seconds. A longer one counts
#: as longer than any wait and becomes a sleep until the timeout.
_MAX_SLEEP: float = float(2**31 - 1)

#: The most that the sleep function is asked for in one request, in seconds:
#: about 48 days. `time.sleep` on Windows counts in milliseconds and raises
#: `OverflowError` above `ULONG_MAX` of them, which is 4,294,967 seconds.
_MAX_REQUEST: float = float(2**22)

#: The Unix epoch (1970-01-01) as a naive ``datetime``, used as a reference.
# There might be a better way to get the epoch with tzinfo; please open a
# pull request if you know one.
epoch = datetime.datetime(year=1970, month=1, day=1)


def timedelta_to_seconds(delta: datetime.timedelta) -> _aliases.Number:
    """Convert a timedelta to seconds with the microseconds as fraction.

    Note that this method has become largely obsolete with the
    `timedelta.total_seconds()` method introduced in Python 2.7.

    >>> from datetime import timedelta
    >>> '%d' % timedelta_to_seconds(timedelta(days=1))
    '86400'
    >>> '%d' % timedelta_to_seconds(timedelta(seconds=1))
    '1'
    >>> '%.6f' % timedelta_to_seconds(timedelta(seconds=1, microseconds=1))
    '1.000001'
    >>> '%.6f' % timedelta_to_seconds(timedelta(microseconds=1))
    '0.000001'

    Anything that is not a timedelta raises ``TypeError``. For a value that
    may be a number of seconds already, use `delta_to_seconds`. A subclass
    is read by the days, seconds and microseconds it stores.
    """
    if type(delta) is not _TIMEDELTA:
        if not _special.is_a(delta, datetime.timedelta):
            raise TypeError(
                'delta must be a timedelta, not '
                f'{_special.describe_class(delta)}: '
                f'{_special.describe(delta)}'
            )
        # The fields that a subclass stores, which its sums use, and not
        # what its own `days`, `seconds` or `microseconds` say.
        delta = _plain_timedelta(delta)

    # Only convert to float if needed. `total_seconds()` of a plain
    # timedelta divides the whole microseconds by 10**6 once, which is the
    # one rounding of `(seconds * 10**6 + microseconds) / 10**6`. Adding a
    # float fraction to a large number of seconds would lose digits.
    if delta.microseconds:
        return delta.total_seconds()
    return delta.seconds + delta.days * 86400


def delta_to_seconds(interval: _aliases.delta_type) -> _aliases.Number:
    """
    Convert a timedelta to seconds.

    >>> delta_to_seconds(datetime.timedelta(seconds=1))
    1
    >>> delta_to_seconds(datetime.timedelta(seconds=1, microseconds=1))
    1.000001
    >>> delta_to_seconds(1)
    1
    >>> delta_to_seconds('whatever')  # doctest: +ELLIPSIS
    Traceback (most recent call last):
        ...
    TypeError: Unknown type ...
    """
    # The common plain values first, before the checks by class. A plain
    # timedelta is converted here, as `timedelta_to_seconds` converts it.
    if type(interval) is datetime.timedelta:
        if interval.microseconds:
            return interval.total_seconds()
        return interval.seconds + interval.days * 86400
    elif type(interval) is float or type(interval) is int:
        return interval
    elif _special.is_a(interval, datetime.timedelta):
        return timedelta_to_seconds(interval)
    elif _special.is_a(interval, (int, float)):
        return interval
    else:
        raise TypeError(
            f'Unknown type {_special.describe_class(interval)}: '
            f'{_special.describe(interval)}'
        )


def delta_to_seconds_or_none(
    interval: _aliases.delta_type | None,
) -> _aliases.Number | None:
    """Convert a timedelta to seconds, passing ``None`` through unchanged.

    Args:
        interval: A timedelta or a number of seconds, or ``None``.

    Returns:
        The interval in seconds, or ``None`` when ``interval`` is ``None``.

    >>> delta_to_seconds_or_none(datetime.timedelta(seconds=2))
    2
    >>> delta_to_seconds_or_none(None) is None
    True
    """
    if interval is None:
        return None
    # A plain timedelta is converted here, as `timedelta_to_seconds`
    # converts it.
    if type(interval) is datetime.timedelta:
        if interval.microseconds:
            return interval.total_seconds()
        return interval.seconds + interval.days * 86400
    return delta_to_seconds(interval)


def _duration_to_seconds(duration: _aliases.delta_type, name: str) -> float:
    """Convert a duration to float seconds, rejecting nan.

    An int beyond the float range becomes infinity with the sign of the
    int, so it behaves as ``float('inf')`` does in the same place.

    Args:
        duration: A timedelta or a number of seconds.
        name: The name of the parameter, for the error message.

    Raises:
        ValueError: If the duration is nan.
    """
    if type(duration) is int:
        # Never nan, and beyond the float range it is infinity.
        return _durations.saturating_float(duration)
    if type(duration) is float and not math.isnan(duration):
        # A plain float that is not nan is its own number of seconds.
        return duration
    return _durations.to_seconds(delta_to_seconds(duration), name)


def _duration_to_seconds_or_none(
    duration: _aliases.delta_type | None, name: str
) -> float | None:
    """Convert a duration to float seconds, passing ``None`` through."""
    if duration is None:
        return None
    return _duration_to_seconds(duration, name)


def _multiplier_to_float(interval_multiplier: typing.Any) -> float:
    """Check the interval multiplier and convert it to a float.

    The type is checked first, then the number is read once, exactly, with
    ``_special.snapshot``, and that plain number is checked for nan and for
    its sign, so a ``Fraction(-1, 10**400)`` that becomes ``-0.0`` as a
    float is still negative. Only then is it converted to a float, where a
    finite multiplier beyond the float range, such as ``10**400`` or
    ``Fraction(10**400)``, becomes infinity. Left as it is, it would
    overflow in the first multiplication with the float interval. The
    comparisons and the ``__float__`` of a subclass take no part.

    Raises:
        TypeError: If the multiplier is not a real number, a complex one
            included.
        ValueError: If the multiplier is nan, negative or infinite.
    """
    multiplier: float
    if type(interval_multiplier) is int or type(interval_multiplier) is float:
        # A plain number is its own snapshot. Its float fails the range
        # check below when it is nan or negative, or an int beyond the
        # float range.
        multiplier = _durations.saturating_float(interval_multiplier)
    else:
        multiplier = _snapshot_multiplier(interval_multiplier)
    # False for nan as well, which compares false with everything.
    if not 0 <= multiplier < _durations.INFINITY:
        raise ValueError(
            'interval_multiplier must be finite and not negative: '
            f'{_special.describe(interval_multiplier)}'
        )
    return multiplier


def _snapshot_multiplier(interval_multiplier: typing.Any) -> float:
    """Read a multiplier of another type than int or float as a float.

    Returns:
        The float of the snapshot, or nan when the snapshot is nan or
        negative, which the range check of ``_multiplier_to_float``
        refuses.

    Raises:
        TypeError: If the multiplier is not a real number.
    """
    number: typing.Any = None
    # `float()` reads text and other buffers, such as a `memoryview`, as a
    # number. Only a value whose type converts as a number gets that far,
    # and text never does, even of a subclass with such a method.
    if _special.converts_as_number(interval_multiplier):
        with contextlib.suppress(TypeError):
            number = _special.snapshot(interval_multiplier)
    if number is None:
        raise TypeError(
            'interval_multiplier must be a number, not '
            f'{_special.describe_class(interval_multiplier)}: '
            f'{_special.describe(interval_multiplier)}'
        )
    # A nan is asked for first: comparing a `Decimal` nan raises.
    if not _special.is_nan(number) and number >= 0:
        return _durations.saturating_float(number)
    return float('nan')


def _backoff_arguments(
    interval: _aliases.delta_type,
    interval_multiplier: float,
    maximum_interval: _aliases.delta_type | None,
) -> tuple[float, float, float | None]:
    """Check and convert the interval arguments of the timeout generators.

    Returns:
        The interval in seconds, the multiplier and the maximum interval in
        seconds. The maximum is None when there is none, which includes a
        maximum of zero.

    Raises:
        ValueError: If the interval or the maximum is negative or nan, or
            if the multiplier is negative, nan, infinite or beyond the
            float range.
        TypeError: If the multiplier is not a real number.
    """
    float_interval: float = _duration_to_seconds(interval, 'interval')
    if float_interval < 0:
        raise ValueError(
            f'interval must not be negative: {_special.describe(interval)}'
        )

    multiplier: float = _multiplier_to_float(interval_multiplier)

    float_maximum: float | None = _duration_to_seconds_or_none(
        maximum_interval, 'maximum_interval'
    )
    if float_maximum is not None and float_maximum < 0:
        raise ValueError(
            'maximum_interval must not be negative: '
            f'{_special.describe(maximum_interval)}'
        )
    # Zero is not a maximum here, it means the same as `None`.
    return float_interval, multiplier, float_maximum or None


def _plain_generator_arguments(  # noqa: C901 - one flat run of type checks
    plain_timeout: object,
    plain_interval: object,
    plain_multiplier: object,
    plain_maximum: object,
) -> tuple[float, float, float, float | None] | None:
    """Check the plain arguments of the timeout generators at once.

    A plain int, float or timedelta duration and a plain int or float
    multiplier are read inline, in one call, as the generators run for
    every call. The checks are those of ``_duration_to_seconds`` and
    ``_backoff_arguments``, on the same floats.

    Returns:
        What those return for the arguments: the timeout, the interval,
        the multiplier and the maximum, as floats. None when an argument
        is of another type, an int beyond the float range, or is refused,
        so the caller runs the full checks, which raise the error in
        their own order.
    """
    # The same objects, typed for the plain int, float and timedelta calls.
    timeout: typing.Any = plain_timeout
    interval: typing.Any = plain_interval
    interval_multiplier: typing.Any = plain_multiplier
    maximum_interval: typing.Any = plain_maximum
    kind: type[object]
    try:
        kind = type(plain_timeout)
        if kind is _TIMEDELTA:
            float_timeout: float = timeout.total_seconds()
        elif kind is float or kind is int:
            float_timeout = float(timeout)
        else:
            return None
        kind = type(plain_interval)
        if kind is _TIMEDELTA:
            float_interval: float = interval.total_seconds()
        elif kind is float or kind is int:
            float_interval = float(interval)
        else:
            return None
        kind = type(plain_multiplier)
        if kind is not float and kind is not int:
            return None
        multiplier: float = float(interval_multiplier)
        kind = type(plain_maximum)
        float_maximum: float | None = None
        if kind is _TIMEDELTA:
            float_maximum = maximum_interval.total_seconds()
        elif kind is float or kind is int:
            float_maximum = float(maximum_interval)
        elif maximum_interval is not None:
            return None
    except OverflowError:
        return None
    # Each check is false for nan, which compares false with everything.
    if not (
        float_timeout == float_timeout
        and float_interval >= 0
        and 0 <= multiplier < _durations.INFINITY
    ):
        return None
    if float_maximum is None:
        return float_timeout, float_interval, multiplier, None
    if not float_maximum >= 0:
        return None
    # Zero is not a maximum here, it means the same as `None`.
    return float_timeout, float_interval, multiplier, float_maximum or None


def _generator_arguments(
    timeout: _aliases.delta_type,
    interval: _aliases.delta_type,
    interval_multiplier: float,
    maximum_interval: _aliases.delta_type | None,
) -> tuple[float, float, float, float | None]:
    """Check and convert every argument of the timeout generators.

    The timeout first, then what ``_backoff_arguments`` checks, in that
    order, so the first error is the one of 5.0.0.
    """
    float_timeout: float = _duration_to_seconds(timeout, 'timeout')
    return (
        float_timeout,
        *_backoff_arguments(interval, interval_multiplier, maximum_interval),
    )


def _sleep_requests(
    sleep: float, end: float
) -> collections.abc.Iterator[float]:
    """Yield what the sleep function is asked for one sleep of ``sleep``.

    A sleep up to ``_MAX_SLEEP`` is slept in full, even when it runs past
    the deadline. A longer one, infinite included, becomes a sleep until
    the deadline. Without a deadline there is nothing to sleep until. No
    request is longer than ``_MAX_REQUEST``, so a sleep above that is
    asked for in consecutive pieces. A shorter one is one request for
    exactly that sleep.

    Args:
        sleep: The sleep in seconds, after the maximum interval was applied.
        end: The deadline on the ``time.perf_counter`` clock.

    Raises:
        ValueError: If the sleep is longer than ``_MAX_SLEEP`` and the
            deadline is infinite.
    """
    if sleep <= _MAX_SLEEP:
        # The pieces come from the sleep alone, without a look at the
        # clock, and the subtraction is exact for floats of this size.
        while sleep > _MAX_REQUEST:
            yield _MAX_REQUEST
            sleep -= _MAX_REQUEST
        yield sleep
        return

    if end == _durations.INFINITY:
        raise ValueError(
            f'cannot sleep {sleep!r} seconds without a timeout: the longest '
            f'sleep is {_MAX_SLEEP!r} seconds'
        )

    while True:
        remaining: float = end - time.perf_counter()
        if remaining <= 0:
            return
        yield min(remaining, _MAX_REQUEST)


def _long_sleep(sleep: float, end: float) -> None:
    """Sleep longer than ``_MAX_REQUEST``, in the requests it takes."""
    request: float
    for request in _sleep_requests(sleep, end):
        time.sleep(request)


async def _long_async_sleep(sleep: float, end: float) -> None:
    """Sleep longer than ``_MAX_REQUEST`` on the event loop, in requests."""
    import asyncio

    request: float
    for request in _sleep_requests(sleep, end):
        await asyncio.sleep(request)


#: The timedelta class, for the checks of the exact type on the paths that
#: run for every call.
_TIMEDELTA: type[datetime.timedelta] = datetime.timedelta

#: The class of a fixed UTC offset. It cannot be subclassed.
_TIMEZONE: type[datetime.timezone] = datetime.timezone

#: A timedelta of zero, the bound of the checks of the truncation.
_NO_TIME: datetime.timedelta = datetime.timedelta(0)

#: The default precision of ``format_time``.
_ONE_SECOND: datetime.timedelta = datetime.timedelta(seconds=1)


def _plain_timedelta(value: datetime.timedelta) -> datetime.timedelta:
    """Return a timedelta of any subclass as a plain ``timedelta``.

    The sum of the base class reads the days, seconds and microseconds that
    the value stores and returns a plain ``timedelta``. No operator,
    ordering or attribute of a subclass takes part, so the range checks of
    the truncation compare these plain values and ask nothing of the
    subclass that 4.2.2 did not ask.
    """
    return datetime.timedelta.__add__(value, _NO_TIME)


def _subtracts_as(
    base: type[datetime.datetime] | type[datetime.timedelta],
    left: object,
    right: datetime.timedelta,
) -> bool:
    """Tell whether ``left - right`` runs the subtraction of ``base``.

    That is so when the type of ``left`` inherits ``__sub__`` from
    ``base``, and the reflected ``__rsub__`` of ``right`` does not come
    first with one of its own. Python tries the reflected operation first
    when the type of ``right`` is a subclass of the type of ``left``. Only
    then does the subtraction depend on nothing but the stored values, so
    its result can be settled in advance.
    """
    left_type: type = type(left)
    right_type: type = type(right)
    # Read from the namespaces of the classes, past any metaclass.
    if _special.class_attribute(
        left_type, '__sub__'
    ) is not _special.class_attribute(base, '__sub__'):
        return False
    reflected_first: bool = right_type is not left_type and _special.has_base(
        right_type, left_type
    )
    return not reflected_first or _special.class_attribute(
        right_type, '__rsub__'
    ) is _special.class_attribute(datetime.timedelta, '__rsub__')


class _WallClock(typing.NamedTuple):
    """The ``datetime`` class that defines the fields, with its readers.

    ``base`` is the class past a subclass that replaced
    ``datetime.datetime`` in its module, as ``freezegun.freeze_time`` does.
    The truncation reads the wall clock, compares the subtraction and
    counts the range with it, so a method of the replacement is never
    called on a plain datetime (TIME-R25-01). The class is kept in this
    record and not in a name of the module, because ``freeze_time``
    replaces every name of a loaded module that refers to the real class
    (TIME-R26-02).
    """

    #: The class that defines the fields.
    base: type[datetime.datetime]
    #: Read the wall clock a datetime stores, as an instance of ``base``.
    read: typing.Callable[[datetime.datetime], datetime.datetime]
    #: Read the ``tzinfo`` a datetime stores, past a property of a
    #: subclass (TIME-R13-FG-01).
    read_tzinfo: typing.Callable[[datetime.datetime], typing.Any]


def _wall_clock() -> _WallClock:
    """Return the record of the class that defines the fields of a datetime.

    It is made on first use and kept, so importing this module reads no
    more of the ``datetime`` module than 4.2.2 did, and a class in it that
    is no class, such as a ``unittest.mock`` object, is not touched by an
    import (TIME-R26-01). The class comes from the namespace of the
    ``datetime`` module, or of the C module ``_datetime`` where the
    ``datetime`` module holds no class by that name.
    """
    return _WALL_CLOCK[0] if _WALL_CLOCK else _new_wall_clock()


def _new_wall_clock() -> _WallClock:
    """Resolve the class that defines the fields, and make its readers.

    The record is kept in ``_WALL_CLOCK`` and returned.
    """
    module_name: str
    for module_name in ('datetime', '_datetime'):
        base: typing.Any = _special.field_class(
            module_name, 'datetime', 'hour'
        )
        if base is not None:
            clock: _WallClock = _WallClock(
                base,
                _special.wall_clock_reader(base),
                typing.cast(
                    typing.Any, _special.class_attribute(base, 'tzinfo')
                ).__get__,
            )
            _WALL_CLOCK.append(clock)
            return clock
    raise TypeError(
        'datetime.datetime is no class with the fields of a datetime'
    )


#: The record of ``_wall_clock``, empty until its first use. A list, so
#: the record is made once without a name of the module to rebind.
_WALL_CLOCK: list[_WallClock] = []


def _truncate_wall_clock(
    timestamp: datetime.datetime, precision: datetime.timedelta
) -> datetime.datetime:
    """Truncate a datetime to ``precision`` on its own wall clock.

    The distance to the naive epoch is counted in whole microseconds, so
    the result is exact for every datetime, in every local zone and on
    every platform. A result before the first datetime becomes that first
    datetime. Whether it is before the first datetime is settled with the
    operators of the base classes, on plain values, and only where the
    subtraction of the base class is the one that runs. A subtraction of a
    subclass is called, and its error stands. Where it gives a datetime
    other than the input itself, and the remainder is a timedelta from
    zero to the distance to the first datetime, the result is the
    truncated wall clock, as the base classes count it: the own result
    can keep more than the fields hold, such as the nanoseconds of
    ``pandas.Timestamp``, or count an aware value in absolute time, across
    a transition of its zone (TIME-R10-01). Any other result of the
    subclass stands, so ``pandas.NaT``, which gives itself back, is
    written as ``NaT``.

    An aware result keeps the UTC offset of the input, as a fixed zone,
    also where its truncated wall time falls in a gap or a repeated hour of
    the zone of the input, or on the other side of a transition. Where the
    input has no offset, the result has no ``tzinfo``, so it is written
    without an offset as the input is, also where the zone of the input
    has one at the truncated time (TIME-FINAL-03). The ``fold`` of the
    input is put back on the result either way.
    """
    clock: _WallClock | None = None
    base: type[datetime.datetime]
    wall_clock: datetime.datetime
    if type(timestamp) is datetime.datetime:
        # The class of the module, read now, as `a8cac35` did: the wall
        # clock, the subtraction check and the range arithmetic all use
        # the class of the input. A mock or a replacement in the module
        # that the input is no instance of does not match, and takes the
        # record below (TIME-R13-PERF-02).
        base = datetime.datetime
        wall_clock = timestamp.replace(tzinfo=None)
    else:
        clock = _WALL_CLOCK[0] if _WALL_CLOCK else _new_wall_clock()
        base = clock.base
        # Read from the fields the datetime stores: the `replace` of a
        # subclass can give another wall clock than the one its own sums
        # use.
        wall_clock = (
            timestamp.replace(tzinfo=None)
            if type(timestamp) is base
            else clock.read(timestamp)
        )
    remainder: datetime.timedelta = (wall_clock - epoch) % precision
    result: datetime.datetime
    by_base: bool = _special.is_a(
        remainder, datetime.timedelta
    ) and _subtracts_as(base, timestamp, remainder)
    if by_base and _plain_timedelta(remainder) > base.__sub__(
        wall_clock, base.min
    ):
        result = base.min.replace(tzinfo=timestamp.tzinfo)
    else:
        result = timestamp - remainder
    if type(timestamp) is datetime.datetime and (
        timestamp.tzinfo is None or type(timestamp.tzinfo) is datetime.timezone
    ):
        # A plain datetime without an offset, or with a fixed one, which
        # the result of the subtraction of the base class has as well.
        return result.replace(fold=timestamp.fold)
    offset: datetime.timedelta | None = datetime.datetime.utcoffset(timestamp)
    if (
        not by_base
        and result is not timestamp
        and _special.is_a(result, datetime.datetime)
    ):
        truncated: datetime.datetime | None = _truncated(
            base, wall_clock, remainder
        )
        if truncated is not None:
            # The own `-` of the subclass ran, and its result stands only
            # as a check: it can keep more than the fields hold, such as
            # the nanoseconds of `pandas.Timestamp`, and count an aware
            # value in absolute time, across a transition of its zone.
            # The truncated wall clock is the result (TIME-R10-01). The
            # input itself, as `pandas.NaT` gives back, is no wall clock.
            kept: datetime.tzinfo | None = (
                None
                if offset is None
                else datetime.timezone(_plain_timedelta(offset))
            )
            return truncated.replace(tzinfo=kept, fold=timestamp.fold)
    if type(result) is base:
        if offset is None:
            return result.replace(tzinfo=None, fold=timestamp.fold)
        zone: datetime.timezone = datetime.timezone(_plain_timedelta(offset))
        return result.replace(tzinfo=zone, fold=timestamp.fold)
    # The `tzinfo` the input stores, read past a property of a subclass.
    reader: _WallClock = _wall_clock() if clock is None else clock
    zoned: bool = reader.read_tzinfo(timestamp) is not None
    return _put_back(base, result, offset, timestamp.fold, by_base, zoned)


def _truncated(
    base: type[datetime.datetime],
    wall_clock: datetime.datetime,
    remainder: object,
) -> datetime.datetime | None:
    """Return the wall clock less the remainder, by the base classes.

    ``base`` is the ``datetime`` class that defines the fields.

    None where the remainder is no timedelta, or no plain one would be:
    below zero, or past the distance to the first datetime. Only the
    subtraction of a subclass can then say what the result is.
    """
    if _special.is_a(remainder, datetime.timedelta):
        plain: datetime.timedelta = _plain_timedelta(remainder)
        room: datetime.timedelta = base.__sub__(wall_clock, base.min)
        if _NO_TIME <= plain <= room:
            return base.__sub__(wall_clock, plain)
    return None


def _put_back(
    base: type[datetime.datetime],
    result: datetime.datetime,
    offset: datetime.timedelta | None,
    fold: int,
    by_base: bool,
    zoned: bool,
) -> datetime.datetime:
    """Return a result of a subclass with the offset and ``fold`` of the input.

    Where the subtraction of ``datetime.datetime`` made the result, of the
    subclass, its ``replace`` puts them back as well: the own ``replace``
    of the subclass can give another datetime. A subclass with a
    subtraction of its own makes the result itself where no wall clock is
    truncated, for a remainder that is no timedelta or is below zero, and
    its own ``replace`` is asked, as the ``replace`` of the base class may
    not be able to make one. So is a result that is no datetime.
    Without an offset the result of an input with a ``tzinfo``, as
    ``zoned`` tells, gets none, so it is written without an offset, as the
    input is (TIME-FINAL-03). ``base`` is the ``datetime`` class that
    defines the fields.
    """
    changes: dict[str, typing.Any] = {'fold': fold}
    if offset is not None:
        changes['tzinfo'] = datetime.timezone(_plain_timedelta(offset))
    elif zoned:
        changes['tzinfo'] = None
    if by_base and _special.is_a(result, datetime.datetime):
        return base.replace(result, **changes)
    replaced: datetime.datetime = result.replace(**changes)
    return replaced


def _check_precision(precision: datetime.timedelta) -> None:
    """Raise for a precision that is not a positive timedelta."""
    if not _special.is_a(precision, datetime.timedelta):
        raise TypeError(
            'precision must be a timedelta, not '
            f'{_special.describe_class(precision)}: '
            f'{_special.describe(precision)}'
        )
    # Compared as a plain value: the ordering of a subclass has no say.
    if _plain_timedelta(precision) <= _NO_TIME:
        raise ValueError(
            f'precision must be positive, not {_special.describe(precision)}'
        )


def _truncate_timedelta(
    delta: datetime.timedelta, precision: datetime.timedelta
) -> datetime.timedelta:
    """Truncate a timedelta to ``precision``, stopping at the smallest one.

    Only a truncated value before the smallest timedelta is replaced by
    it, and only where the subtraction of the base class is the one that
    runs. A subtraction of a subclass, reflected or not, is called, so its
    result stands and an ``OverflowError`` it raises is passed on. The
    check is settled on plain values, so ``%`` and ``-`` are all that a
    subclass is asked for, as in 4.2.2.
    """
    remainder: datetime.timedelta = delta % precision
    # Only a timedelta above zero can take `delta` below the smallest one.
    # A `%` of a subclass can give anything, which is subtracted as it is.
    if _special.is_a(remainder, datetime.timedelta) and _subtracts_as(
        datetime.timedelta, delta, remainder
    ):
        plain_remainder: datetime.timedelta = _plain_timedelta(remainder)
        # The remainder is above zero, so the smallest timedelta plus the
        # remainder is always in range, where `delta -
        # datetime.timedelta.min` overflows for a large `delta`.
        if (
            plain_remainder > _NO_TIME
            and _plain_timedelta(delta)
            < datetime.timedelta.min + plain_remainder
        ):
            return datetime.timedelta.min
    return delta - remainder


def format_time(
    timestamp: _aliases.timestamp_type,
    precision: datetime.timedelta = _ONE_SECOND,
) -> str:
    """Formats timedelta/datetime/seconds.

    >>> format_time('1')
    '0:00:01'
    >>> format_time(1.234)
    '0:00:01'
    >>> format_time(1)
    '0:00:01'
    >>> format_time(datetime.datetime(2000, 1, 2, 3, 4, 5, 6))
    '2000-01-02 03:04:05'
    >>> format_time(datetime.datetime(1900, 1, 2, 3, 4, 5))
    '1900-01-02 03:04:05'
    >>> format_time(datetime.date(2000, 1, 2))
    '2000-01-02'
    >>> format_time(datetime.timedelta(seconds=3661))
    '1:01:01'
    >>> format_time(None)
    '--:--:--'

    A number of seconds is rounded to the nearest microsecond before it is
    truncated, the way ``datetime.timedelta`` reads a float. A value within
    half a microsecond below a whole second therefore shows that second:

    >>> format_time(0.9999996)
    '0:00:01'
    >>> format_time(0.9999994)
    '0:00:00'

    The ``precision`` has to be a positive timedelta. Anything else raises
    ``TypeError`` or ``ValueError`` before the timestamp is looked at:

    >>> format_time(1.234, datetime.timedelta(0))
    Traceback (most recent call last):
        ...
    ValueError: precision must be positive, not datetime.timedelta(0)

    A datetime is truncated to ``precision`` on the wall clock it shows,
    whatever the local time zone is, read from the fields it stores. An
    aware datetime keeps its own UTC offset, also where the truncated wall
    time falls in a gap or a repeated hour of its zone, or before a
    transition of it:

    >>> hour = datetime.timedelta(hours=1)
    >>> format_time(datetime.datetime(2024, 6, 15, 13, 45, 30), hour)
    '2024-06-15 13:00:00'
    >>> utc = datetime.timezone.utc
    >>> format_time(datetime.datetime(2000, 1, 2, 3, 4, 5, tzinfo=utc))
    '2000-01-02 03:04:05+00:00'
    >>> format_time(format_time)  # doctest: +ELLIPSIS
    Traceback (most recent call last):
        ...
    TypeError: Unknown type ...

    """
    # The default precision needs no check, and neither does a plain
    # positive timedelta, which `_check_precision` accepts.
    if precision is not _ONE_SECOND and (
        type(precision) is not _TIMEDELTA or precision <= _NO_TIME
    ):
        _check_precision(precision)

    # The common plain values first, before the checks by class. The type
    # is read once, and the value is narrowed by it.
    cls: type = type(timestamp)
    value: typing.Any = timestamp
    if cls is _TIMEDELTA and type(precision) is _TIMEDELTA:
        # The most common call, from progress bars, before the others.
        return _plain_timedelta_text(value, precision)
    if cls is float or cls is int:
        timestamp = _seconds_to_timedelta(value)
    elif cls is datetime.datetime:
        return _format_plain_datetime(value, precision)
    elif cls is datetime.date:
        return str(timestamp)
    elif cls is not _TIMEDELTA and timestamp is not None:
        timestamp = _number_to_timedelta(timestamp)

    # Truncate the number to the given precision. A timedelta counts in
    # whole microseconds, which keeps the modulo exact. In float seconds
    # `1.0 % 0.1` is just under 0.1 and the result drops a whole step.
    if type(timestamp) is datetime.timedelta and type(precision) is _TIMEDELTA:
        return _plain_timedelta_text(timestamp, precision)
    elif _special.is_a(timestamp, datetime.timedelta):
        return str(_truncate_timedelta(timestamp, precision))
    elif timestamp is None:
        return '--:--:--'
    else:
        return _format_date(timestamp, precision)


def _plain_timedelta_text(
    timestamp: datetime.timedelta, precision: datetime.timedelta
) -> str:
    """Format a plain timedelta truncated to a plain positive precision.

    Truncated to whole seconds, a timedelta keeps its days and seconds,
    and its text only drops the ``.ffffff`` that a timedelta with
    microseconds ends with, so that needs no arithmetic and cannot
    overflow. For another precision the remainder lies from zero to below
    the precision, and the subtraction of the base class overflows exactly
    where the result is below the smallest timedelta.
    """
    if precision is _ONE_SECOND:
        text: str = str(timestamp)
        return text[:-7] if timestamp.microseconds else text
    try:
        return str(timestamp - timestamp % precision)
    except OverflowError:
        return str(_TIMEDELTA.min)


def _format_plain_datetime(
    timestamp: datetime.datetime, precision: datetime.timedelta
) -> str:
    """Format a datetime of the class of the ``datetime`` module.

    Without a ``tzinfo``, or with a fixed ``datetime.timezone``, and with a
    plain precision, the truncated wall clock is the input less the
    remainder, as ``_truncate_wall_clock`` computes it, and the ``fold``
    that it puts back does not show in the text of such a datetime. To
    whole seconds that is the input without its microseconds, as the naive
    epoch is a whole second. A subtraction that overflows is one below the
    first datetime, which is the result then. Any other datetime takes
    ``_truncate_wall_clock``.
    """
    tzinfo: datetime.tzinfo | None = timestamp.tzinfo
    if type(precision) is not _TIMEDELTA or not (
        tzinfo is None or type(tzinfo) is _TIMEZONE
    ):
        return str(_truncate_wall_clock(timestamp, precision))
    if precision is _ONE_SECOND:
        return str(
            timestamp.replace(microsecond=0)
            if timestamp.microsecond
            else timestamp
        )
    wall_clock: datetime.datetime = (
        timestamp if tzinfo is None else timestamp.replace(tzinfo=None)
    )
    remainder: datetime.timedelta = (wall_clock - epoch) % precision
    try:
        return str(timestamp - remainder)
    except OverflowError:
        return str(datetime.datetime.min.replace(tzinfo=tzinfo))


def _number_to_timedelta(timestamp: typing.Any) -> typing.Any:
    """Return a number of seconds, or its text, as a timedelta.

    None for a number out of the timedelta range, and nan. Any other value
    is returned as it is.

    Text is parsed as a plain copy of the characters it holds, made by the
    slicing of ``str`` itself, so the ``ValueError`` of text that is no
    number never asks a ``str`` subclass for its ``repr`` (TIME-R10-05),
    and the copy runs no ``__len__`` of it, as ``str.__str__`` of PyPy
    does (TIME-R20-03). A subclass whose type converts it as a number, by a
    ``__float__`` or an ``__index__`` of its own, is converted by that, as
    ``float()`` did in 4.2.2.
    """
    if type(timestamp) is str:
        # Plain text is parsed as it is, which is what the copy below holds.
        return _seconds_to_timedelta(float(timestamp))
    if _special.is_a(timestamp, str):
        cls: type = type(timestamp)
        timestamp = float(
            timestamp
            if _special.type_has(cls, '__float__')
            or _special.type_has(cls, '__index__')
            else _special.copy_text(timestamp)
        )
    elif not _special.is_a(timestamp, (int, float)):
        return timestamp
    return _seconds_to_timedelta(timestamp)


def _seconds_to_timedelta(seconds: float) -> datetime.timedelta | None:
    """Return a number of seconds as a timedelta.

    None for a number out of the timedelta range, and for nan. The second
    argument is the ``seconds`` of the constructor, given by position,
    which is faster than by keyword.
    """
    try:
        return _TIMEDELTA(0, seconds)
    except (OverflowError, ValueError):
        # Too large for a timedelta, or not a number at all: nan raises a
        # ValueError where infinity raises an OverflowError.
        return None


def _format_date(timestamp: object, precision: datetime.timedelta) -> str:
    """Format a datetime or a date for ``format_time``.

    Raises:
        TypeError: If ``timestamp`` is neither.
    """
    if _special.is_a(timestamp, datetime.datetime):
        return str(_truncate_wall_clock(timestamp, precision))
    elif _special.is_a(timestamp, datetime.date):
        return str(timestamp)
    else:
        raise TypeError(
            f'Unknown type {_special.describe_class(timestamp)}: '
            f'{_special.describe(timestamp)}'
        )


def timeout_generator(  # noqa: C901 - steady and growing intervals are two loops
    timeout: _aliases.delta_type,
    interval: _aliases.delta_type = datetime.timedelta(seconds=1),
    iterable: collections.abc.Iterable[_T]
    | collections.abc.Callable[
        [], collections.abc.Iterable[_T]
    ] = itertools.count,  # type: ignore[assignment]
    interval_multiplier: float = 1.0,
    maximum_interval: _aliases.delta_type | None = None,
) -> collections.abc.Iterable[_T]:
    """
    Generator that walks through the given iterable (a counter by default)
    until the float_timeout is reached with a configurable float_interval
    between items.

    This can be used to limit the time spent on a slow operation. This can be
    useful for testing slow APIs so you get a small sample of the data in a
    reasonable amount of time.

    After every sleep the interval is multiplied by `interval_multiplier`. No
    sleep is longer than `maximum_interval`, and that includes the first one.
    A `maximum_interval` of `None` or `0` means that there is no maximum.

    The arguments are checked when the first item is requested. A `timeout`
    of nan raises `ValueError`, because no clock ever reaches it. So does an
    `interval` or `maximum_interval` that is negative or nan, and an
    `interval_multiplier` that is negative, nan or infinite. An int that is
    too large for a float, such as `10**400`, is read as infinity for
    `timeout`, `interval` and `maximum_interval`. The `interval_multiplier`
    is converted to a float in the same way, so a finite one beyond the
    float range, `fractions.Fraction(10**400)` included, is refused as
    infinite. One that is not a number raises `TypeError`, and so does a
    complex one, before any other check. The multiplier is read once, as
    the value it stores, and every check uses that value, so the
    comparisons and `__float__` of a subclass are never asked.

    A sleep is not shortened to the timeout, so the generator can run past
    it by one interval. The exception is a sleep of more than `2**31 - 1`
    seconds, which counts as longer than any wait. That includes an
    infinite one, whether it was passed in or reached by multiplying. With
    a finite `timeout` the generator sleeps until the timeout instead.
    Without one it raises `ValueError` when that sleep is due. The sleep
    function is never asked for more than `2**22` seconds at once, which is
    about 48 days: a longer sleep is requested in consecutive pieces.

    >>> for i in timeout_generator(0.1, 0.06):
    ...     # Put your slow code here
    ...     print(i)
    0
    1
    2
    >>> timeout = datetime.timedelta(seconds=0.1)
    >>> interval = datetime.timedelta(seconds=0.06)
    >>> for i in timeout_generator(timeout, interval, itertools.count()):
    ...     print(i)
    0
    1
    2
    >>> for i in timeout_generator(1, interval=0.1, iterable='ab'):
    ...     print(i)
    a
    b

    >>> timeout = datetime.timedelta(seconds=0.1)
    >>> interval = datetime.timedelta(seconds=0.06)
    >>> for i in timeout_generator(timeout, interval, interval_multiplier=2):
    ...     print(i)
    0
    1
    2
    """
    float_timeout: float
    float_interval: float
    multiplier: float
    float_maximum_interval: float | None
    float_timeout, float_interval, multiplier, float_maximum_interval = (
        _plain_generator_arguments(
            timeout, interval, interval_multiplier, maximum_interval
        )
        or _generator_arguments(
            timeout, interval, interval_multiplier, maximum_interval
        )
    )
    iterable_ = iterable() if callable(iterable) else iterable

    end: float = float_timeout + time.perf_counter()
    if multiplier == 1:
        # The interval never changes: the product is the interval itself,
        # and capped once it stays capped. So is the sleep.
        steady_sleep: float = (
            float_interval
            if float_maximum_interval is None
            or float_interval <= float_maximum_interval
            else float_maximum_interval
        )
        for item in iterable_:
            yield item
            if time.perf_counter() >= end:
                break
            if steady_sleep <= _MAX_REQUEST:
                time.sleep(steady_sleep)
            else:
                _long_sleep(steady_sleep, end)
        return

    for item in iterable_:
        yield item

        if time.perf_counter() >= end:
            break

        # The maximum holds for the first sleep as well.
        sleep: float = float_interval
        if (
            float_maximum_interval is not None
            and sleep > float_maximum_interval
        ):
            sleep = float_maximum_interval
        if sleep <= _MAX_REQUEST:
            # One request for exactly that sleep, as `_sleep_requests` asks.
            time.sleep(sleep)
        else:
            _long_sleep(sleep, end)

        # Multiplied first, capped second. A multiplier of zero gives zero,
        # also for an infinite interval, where the product would be nan.
        float_interval = float_interval * multiplier if multiplier else 0.0
        if (
            float_maximum_interval is not None
            and float_interval > float_maximum_interval
        ):
            float_interval = float_maximum_interval


async def aio_timeout_generator(  # noqa: C901 - steady and growing intervals are two loops
    timeout: _aliases.delta_type,  # noqa: ASYNC109
    interval: _aliases.delta_type = datetime.timedelta(seconds=1),
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]]
    | None = None,
    interval_multiplier: float = 1.0,
    maximum_interval: _aliases.delta_type | None = None,
) -> collections.abc.AsyncGenerator[_T, None]:
    """
    Async generator that walks through the given async iterable (a counter by
    default) until the float_timeout is reached with a configurable
    float_interval between items.

    After every sleep the interval is multiplied by `interval_multiplier`. To
    double the interval with each run, specify 2. A value below 1 makes the
    interval shorter with each run. No sleep is longer than
    `maximum_interval`, and that includes the first one. A `maximum_interval`
    of `None` or `0` means that there is no maximum.

    The arguments are checked when the first item is requested. A `timeout`
    of nan raises `ValueError`, because no clock ever reaches it. So does an
    `interval` or `maximum_interval` that is negative or nan, and an
    `interval_multiplier` that is negative, nan or infinite. An int that is
    too large for a float, such as `10**400`, is read as infinity for
    `timeout`, `interval` and `maximum_interval`. The `interval_multiplier`
    is converted to a float in the same way, so a finite one beyond the
    float range, `fractions.Fraction(10**400)` included, is refused as
    infinite. One that is not a number raises `TypeError`, and so does a
    complex one, before any other check. The multiplier is read once, as
    the value it stores, and every check uses that value, so the
    comparisons and `__float__` of a subclass are never asked.

    A sleep is not shortened to the timeout, so the generator can run past
    it by one interval. The exception is a sleep of more than `2**31 - 1`
    seconds, which counts as longer than any wait. That includes an
    infinite one, whether it was passed in or reached by multiplying. With
    a finite `timeout` the generator sleeps until the timeout instead.
    Without one it raises `ValueError` when that sleep is due. The sleep
    function is never asked for more than `2**22` seconds at once, which is
    about 48 days: a longer sleep is requested in consecutive pieces.

    Doctests and asyncio are not friends, so no examples. But this function is
    effectively the same as the `timeout_generator` but it uses `async for`
    instead.
    """
    # Imported lazily so that importing `python_utils.time` for its
    # synchronous helpers (e.g. ``format_time``) does not pull in ``asyncio``.
    import asyncio

    from python_utils import aio

    if iterable is None:
        iterable = typing.cast(
            collections.abc.Callable[[], collections.abc.AsyncIterable[_T]],
            aio.acount,
        )

    float_timeout: float
    float_interval: float
    multiplier: float
    float_maximum_interval: float | None
    float_timeout, float_interval, multiplier, float_maximum_interval = (
        _plain_generator_arguments(
            timeout, interval, interval_multiplier, maximum_interval
        )
        or _generator_arguments(
            timeout, interval, interval_multiplier, maximum_interval
        )
    )
    iterable_ = iterable() if callable(iterable) else iterable

    end: float = float_timeout + time.perf_counter()
    if multiplier == 1:
        # The interval never changes: the product is the interval itself,
        # and capped once it stays capped. So is the sleep.
        steady_sleep: float = (
            float_interval
            if float_maximum_interval is None
            or float_interval <= float_maximum_interval
            else float_maximum_interval
        )
        async for item in iterable_:  # pragma: no branch
            yield item
            if time.perf_counter() >= end:
                break
            if steady_sleep <= _MAX_REQUEST:
                await asyncio.sleep(steady_sleep)
            else:
                await _long_async_sleep(steady_sleep, end)
        return

    async for item in iterable_:  # pragma: no branch
        yield item

        if time.perf_counter() >= end:
            break

        # The maximum holds for the first sleep as well.
        sleep: float = float_interval
        if (
            float_maximum_interval is not None
            and sleep > float_maximum_interval
        ):
            sleep = float_maximum_interval
        if sleep <= _MAX_REQUEST:
            # One request for exactly that sleep, as `_sleep_requests` asks.
            await asyncio.sleep(sleep)
        else:
            await _long_async_sleep(sleep, end)

        # Multiplied first, capped second. A multiplier of zero gives zero,
        # also for an infinite interval, where the product would be nan.
        float_interval = float_interval * multiplier if multiplier else 0.0
        if (
            float_maximum_interval is not None
            and float_interval > float_maximum_interval
        ):
            float_interval = float_maximum_interval


#: The message under which an error of the generator during cleanup of the
#: timeout detector is reported to the event loop.
_DETECTOR_SOURCE_FAILED: str = (
    'aio_generator_timeout_detector source failed while being cancelled'
)


#: The flag of a class defined in Python, by a class statement or
#: ``type()``, and of the classes of C extensions made from a spec. The
#: built-in classes of the interpreter do not have it.
_HEAP_TYPE: int = 1 << 9
#: The flags of a class, read past a metaclass.
_read_flags: typing.Any = type.__dict__['__flags__'].__get__


def _read_task(
    awaitable: collections.abc.Awaitable[_T],
) -> 'asyncio.Future[_T]':
    """Make the task that reads an element, as ``asyncio.wait_for`` did.

    A future of asyncio, such as a task, that ``__anext__`` hands over is
    the future that is waited for, as `asyncio.ensure_future` returned it
    as it is to `asyncio.wait_for` in 4.2.2: a done one gives its result
    at once and a pending one is cancelled itself (TIME-FINAL-01). So is
    any other future, whose class defines ``_asyncio_future_blocking`` and
    whose own value of it is not None (TIME-R14-30, TIME-R20-05). For an
    `asyncio.Future`, a marker in a slot and a plain marker, the class is
    told by its MRO and the namespaces in it, so no ``__class__`` or other
    hook of the caller runs. A marker that is a descriptor or a property
    is told by ``asyncio.isfuture``, as in 4.2.2, which reads
    ``__class__``, looks the marker up on that class first and asks the
    value only when the class lookup succeeds, so the hooks of the caller
    run there (TIME-R22-01, TIME-R23-01). A future of another loop than
    the running one raises ``ValueError`` and is left alone, as
    `asyncio.ensure_future` refused it, except a done one from 3.12 on,
    which gives its result, as ``wait_for`` gave it there (TIME-R11-02,
    TIME-R20-04). A request that is
    neither a future nor can be awaited raises ``TypeError``
    (TIME-R11-03). Any
    other element of a class defined in Python is awaited in a coroutine for
    the task, without asking what it is: `asyncio.iscoroutine` would hash
    its class and ask `collections.abc.Coroutine`, which can run a
    metaclass or a `__class__` of the caller. An element of a built-in
    class, such as the one `__anext__` of an async generator gives, runs
    no code of the caller there, so a coroutine of a built-in class goes
    to the task as it is, which closes it when the task is cancelled
    before its first step. `asyncio.ensure_future` makes the task on every
    version, as it did for `asyncio.wait_for` of 4.2.2: it asks the task
    factory of the loop and gives the task a copy of the context. An
    eager task factory, such as `asyncio.eager_task_factory`, runs the
    first step at once in that copy, while the consumer still has its own
    context entered (TIME-FINAL-02).
    """
    import asyncio

    cls: type = type(awaitable)
    # A future that is no `asyncio.Future`, such as the pure Python one or
    # one of another library, is told by its `_asyncio_future_blocking`, as
    # `asyncio.isfuture` tells it. A plain marker is read from the
    # namespaces, so neither a hook of the future nor its `__class__` runs.
    # For a descriptor `asyncio.isfuture` itself tells it, and runs both
    # (TIME-R14-30, TIME-R20-05, TIME-R22-01, TIME-R23-01).
    future: asyncio.Future[_T] = typing.cast('asyncio.Future[_T]', awaitable)
    if _special.has_base(cls, asyncio.Future):
        # The state and the loop the Future stores, past a `done` or a
        # `get_loop` of a subclass.
        native: typing.Any = vars(asyncio.Future)
        return _checked_future(
            future,
            lambda: native['done'](future),
            lambda: native['get_loop'](future),
        )
    if _future_marker(awaitable, cls):
        # Its loop as asyncio reads it: `get_loop()`, or else `_loop`.
        loop_of: typing.Any = vars(asyncio.futures)['_get_loop']
        return _checked_future(future, future.done, lambda: loop_of(future))
    built_in: bool = not _read_flags(cls) & _HEAP_TYPE
    coroutine: collections.abc.Coroutine[typing.Any, typing.Any, _T]
    if built_in and asyncio.iscoroutine(awaitable):
        coroutine = awaitable
    elif _special.class_attribute(
        cls, '__await__'
    ) is not None or _iterable_coroutine(awaitable):
        # The first `__await__` of the MRO is the one `await` calls, and one
        # set to None disables it, as `collections.abc.Awaitable` tells
        # (TIME-R20-06).
        coroutine = _awaited(awaitable)
    else:
        # Refused before a task is made, as `asyncio.ensure_future` refused
        # it for `wait_for`: no timeout for what cannot be awaited at all
        # (TIME-R11-03).
        raise TypeError(
            'An asyncio.Future, a coroutine or an awaitable is required'
        )
    return asyncio.ensure_future(coroutine)


def _checked_future(
    future: 'asyncio.Future[_T]',
    done: collections.abc.Callable[[], bool],
    loop: collections.abc.Callable[[], object],
) -> 'asyncio.Future[_T]':
    """Return a future to wait for, after the loop checks of ``wait_for``.

    Before 3.12 ``asyncio.wait_for`` handed the future to
    ``asyncio.ensure_future`` with the running loop, which refused one of
    another loop before anything else, done or not. From 3.12 on it passed
    no loop, so a done future gave its result at once, whatever its loop,
    and a pending one was cancelled on its own loop, which a stopped loop
    never runs. Such a pending future is refused here instead, before it
    is cancelled (TIME-R11-02, TIME-R20-04). The same rules hold for an
    ``asyncio.Future`` and for any other future.

    Raises:
        ValueError: If the future belongs to another loop than the running
            one and is to be waited for.
    """
    if sys.version_info >= (3, 12) and done():
        return future
    _check_loop(loop())
    return future


def _future_marker(value: object, cls: type) -> bool:
    """Tell whether a value is a future, as ``asyncio.isfuture`` tells it.

    That is a value whose class has ``_asyncio_future_blocking`` and whose
    own value of it is not None: an instance can store None to opt out of
    a marker its class gives, and set one its class gives as None
    (TIME-R20-05). A slot is read by the descriptor of the slot, and a
    plain value from the namespace of the instance, or else of its class,
    so no code of the caller runs for them. For a marker of the class that
    is a descriptor of another kind, such as a property or a method,
    ``asyncio.isfuture`` itself tells it, as it told it for
    ``asyncio.wait_for`` in 4.2.2: it reads ``__class__`` of the value,
    looks the marker up on that class first, and asks the value only when
    the class lookup succeeds. That path runs the ``__class__`` and the
    descriptor of the caller (TIME-R22-01, TIME-R23-01, TIME-R24-01).
    """
    import asyncio
    import types

    name: str = '_asyncio_future_blocking'
    if not _special.type_has(cls, name):
        return False
    marker: typing.Any = _special.class_attribute(cls, name)
    if type(marker) is types.MemberDescriptorType:
        try:
            return marker.__get__(value) is not None
        except AttributeError:
            # An empty slot, which `asyncio.isfuture` fails on.
            return False
    kind: type[object] = type(typing.cast(object, marker))
    if (
        _special.type_has(kind, '__get__')
        or _special.type_has(kind, '__set__')
        or _special.type_has(kind, '__delete__')
    ):
        # A descriptor of the class gives the marker, and can refuse the
        # class or give None for an instance (TIME-R22-01, TIME-R23-01).
        return asyncio.isfuture(value)
    namespace: dict[str, object] | None = _instance_namespace(value, cls)
    # The methods of `dict` itself, past those of a subclass of it.
    read: typing.Any = dict
    if namespace is not None and read.__contains__(namespace, name):
        stored: object = read.__getitem__(namespace, name)
        return stored is not None
    return marker is not None


def _instance_namespace(value: object, cls: type) -> dict[str, object] | None:
    """Return the ``__dict__`` of an instance, read by its own descriptor.

    The descriptor is the one ``type`` made for the class, so no property
    of the caller runs. None for an instance without one.
    """
    import types

    descriptor: typing.Any = _special.class_attribute(cls, '__dict__')
    if type(descriptor) is not types.GetSetDescriptorType:
        return None
    # `type` stores only a dict there.
    namespace: dict[str, object] = descriptor.__get__(value)
    return namespace


def _iterable_coroutine(value: object) -> bool:
    """Tell whether a value is a generator-based coroutine.

    That is a generator of a function decorated with ``types.coroutine``,
    which ``await`` takes although its class has no ``__await__``. Only a
    plain generator is asked for its code, so no code of the caller runs.
    """
    # Imported lazily, as asyncio is: only the detector needs them, and
    # asyncio has loaded both by then.
    import inspect
    import types

    if type(value) is not types.GeneratorType:
        return False
    code: types.CodeType = typing.cast(typing.Any, value).gi_code
    return bool(code.co_flags & inspect.CO_ITERABLE_COROUTINE)


def _check_loop(loop: object) -> None:
    """Refuse a future of another loop than the running one.

    ``asyncio.ensure_future`` refused it for ``asyncio.wait_for`` with this
    ``ValueError``, before anything waited for or cancelled the future
    (TIME-R11-02).

    Raises:
        ValueError: If ``loop`` is not the running loop.
    """
    import asyncio

    if loop is not asyncio.get_running_loop():
        raise ValueError(
            'The future belongs to a different loop than the one specified '
            'as the loop argument'
        )


async def _awaited(awaitable: collections.abc.Awaitable[_T]) -> _T:
    """Await an awaitable that is no coroutine, for a task to run it."""
    return await awaitable


async def _next_within(
    generator: collections.abc.AsyncGenerator[_T, None], timeout_s: float
) -> _T:
    """Return the next element, or raise ``TimeoutError`` after a timeout.

    The element is requested in a task of its own, which this function
    owns, made by ``_read_task``, as ``asyncio.wait_for`` did before 3.12
    and for a timeout of zero or below. A future of asyncio that
    ``__anext__`` hands over is waited for, and cancelled, itself. On
    Python 3.12 and later the detector reads with a positive timeout in
    the task of the consumer itself (TIME-R13-01) and does not call this
    function. When ``timeout_s`` passes first, or is below zero, the task
    is cancelled and waited for at most ``_tasks.CANCEL_TIMEOUT`` seconds.
    An element or an error that the generator still hands over in that
    time is returned or raised, as ``asyncio.wait_for`` does. A generator
    that delays or ignores its cancellation longer is left running,
    referenced until it ends, and an error it raises then is reported to
    the event loop. A cancellation of the consumer cancels the task the
    same way and
    is raised.

    Raises:
        asyncio.TimeoutError: If the element did not arrive in time.
    """
    # Imported lazily so importing `python_utils.time` stays asyncio-free.
    import asyncio

    from python_utils import _tasks

    awaitable: collections.abc.Awaitable[_T] = generator.__anext__()
    task: asyncio.Future[_T] = _read_task(awaitable)
    # The task is never hashed: a Future of the caller that `__anext__`
    # hands over need not be hashable, as for `wait_for` (TIME-R10-02).
    try:
        if timeout_s > 0:
            await _tasks.wait_at_most((task,), timeout_s)
    except BaseException:
        # The consumer was cancelled while it waited for the element.
        if await _tasks.cancel_one(task, _DETECTOR_SOURCE_FAILED):
            _tasks.report_outcome(task, _DETECTOR_SOURCE_FAILED)
        raise
    if not task.done():
        finished: bool = await _tasks.cancel_one(task, _DETECTOR_SOURCE_FAILED)
        if not finished or task.cancelled():
            raise asyncio.TimeoutError
    return task.result()


async def aio_generator_timeout_detector(
    generator: collections.abc.AsyncGenerator[_T, None],
    timeout: _aliases.delta_type | None = None,  # noqa: ASYNC109
    total_timeout: _aliases.delta_type | None = None,
    on_timeout: collections.abc.Callable[
        [
            collections.abc.AsyncGenerator[_T, None],
            _aliases.delta_type | None,
            _aliases.delta_type | None,
            BaseException,
        ],
        typing.Any,
    ]
    | None = exceptions.reraise,
    **on_timeout_kwargs: collections.abc.Mapping[str, typing.Any],
) -> collections.abc.AsyncGenerator[_T, None]:
    """
    This function is used to detect if an asyncio generator has not yielded
    an element for a set amount of time.

    The `timeout` is the time a single element may take. It starts once
    `__anext__` of the generator has handed over its request, as with
    `asyncio.wait_for`, so the time that `__anext__` itself takes to make
    the request does not count. The `total_timeout` is the time all
    elements together may take. It is checked between elements, so it does
    not end the wait for an element that does not arrive. Only a finite
    `timeout` does that.

    For both, `None`, `0` and `timedelta(0)` mean that there is no such
    timeout, and nan raises `ValueError` when the first element is
    requested. A negative timeout fires at once, unless the request for the
    element is done already, as a done future from `__anext__` or a task
    of an eager task factory can be, as with `asyncio.wait_for`. An int
    that is too large for a float, such as `10**400`, is read as infinity,
    and an infinite timeout never fires. A `timeout` shorter than one turn
    of the event loop races with an element that arrives in the same turn,
    as it did in 4.2.2, so which of the two comes first depends on the
    loop.

    Without a `timeout`, and with an infinite one, the generator is awaited
    in the task of the consumer. A `contextvars.ContextVar` that the
    generator sets is then set for the consumer as well. A cancellation of
    the consumer reaches the generator directly there, and a generator that
    ignores it keeps the consumer waiting: the bounded wait below does not
    cover that path.

    On Python 3.12 and later a positive `timeout` is awaited in the task
    of the consumer as well, under `asyncio.timeout`, as `asyncio.wait_for`
    did there: a `contextvars.ContextVar` that the generator sets, or
    resets with its token, is set for the consumer, and a generator that
    catches its cancellation when the timeout fires keeps the consumer
    waiting, as in 4.2.2. The bounded wait below does not cover that path
    either.

    On Python 3.10 and 3.11, and for a `timeout` below zero on every
    version, each element is requested in a task of its own that the
    detector owns, as `asyncio.wait_for` did. The task gets a copy of the
    context, as the task of `asyncio.wait_for` did, and an element that is
    done when its task is made, as with an eager task factory, is returned
    even for a negative timeout. A future that `__anext__` hands over, an
    `asyncio.Future` or another one that `asyncio.isfuture` takes, is
    waited for itself, without a task, and something that can be neither
    waited for nor awaited raises `TypeError`, as with `asyncio.wait_for`.
    When the timeout fires, or the consumer is cancelled, the task or that
    future is cancelled and waited for at most five seconds. An element or
    an error that the generator still hands over in that time is returned
    or raised, as `asyncio.wait_for` does. A generator that delays or
    ignores its cancellation longer is left running, referenced until it
    ends, and an error it raises then is reported to the event loop.

    The `on_timeout` argument is called with the `generator`, `timeout`,
    `total_timeout`, `exception` and the extra `**kwargs` to this function as
    arguments. It can be a plain function or a coroutine function.
    If `on_timeout` is not specified, the exception is reraised.
    If `on_timeout` is `None`, the exception is silently ignored and the
    generator will finish as normal.
    """
    # Imported lazily so importing `python_utils.time` stays asyncio-free.
    import asyncio

    timeout_s: float | None = _duration_to_seconds_or_none(timeout, 'timeout')
    total_timeout_s: float | None = _duration_to_seconds_or_none(
        total_timeout, 'total_timeout'
    )
    # Zero means the same as `None` for both: no timeout.
    total_timeout_end: float | None = None
    if total_timeout_s:
        total_timeout_end = time.perf_counter() + total_timeout_s

    while True:
        try:
            if (
                total_timeout_end is not None
                and time.perf_counter() >= total_timeout_end
            ):
                raise asyncio.TimeoutError(  # noqa: TRY301
                    'Total timeout reached'
                )

            # An infinite timeout never fires, so it needs no timer.
            if not timeout_s or timeout_s == _durations.INFINITY:
                yield await generator.__anext__()
            elif sys.version_info >= (3, 12) and timeout_s > 0:
                # In the task of the consumer, as `asyncio.wait_for` of
                # 4.2.2 did there (TIME-R13-01). The request is made
                # before the timeout starts, as `wait_for` got it as its
                # argument (TIME-R11-01), and the element is yielded
                # outside the timeout, which covers the wait alone. The
                # request is let go before the element is yielded or a
                # timeout is handled, as `wait_for` let go of it, so the
                # suspended detector keeps no scratch of the request alive
                # (TIME-G11-01). The element is taken out of `received` as
                # it is yielded, so the suspended detector keeps no
                # reference to it either, as `yield await wait_for(...)`
                # kept none (TIME-G12-ELEMENT).
                request: collections.abc.Awaitable[_T] = generator.__anext__()
                received: list[_T] = []
                try:
                    async with asyncio.timeout(timeout_s):
                        received.append(await request)
                finally:
                    del request
                yield received.pop()
            else:
                yield await _next_within(generator, timeout_s)

        except asyncio.TimeoutError as exception:  # noqa: PERF203
            if on_timeout is not None:
                result: typing.Any = on_timeout(
                    generator,
                    timeout,
                    total_timeout,
                    exception,
                    **on_timeout_kwargs,
                )
                # A coroutine function hands back something to await, a
                # plain function has already done its work by now.
                if _special.is_a(result, collections.abc.Awaitable):
                    await result
            break

        except StopAsyncIteration:
            break


def aio_generator_timeout_detector_decorator(
    timeout: _aliases.delta_type | None = None,
    total_timeout: _aliases.delta_type | None = None,
    on_timeout: collections.abc.Callable[
        [
            collections.abc.AsyncGenerator[typing.Any, None],
            _aliases.delta_type | None,
            _aliases.delta_type | None,
            BaseException,
        ],
        typing.Any,
    ]
    | None = exceptions.reraise,
    **on_timeout_kwargs: collections.abc.Mapping[str, typing.Any],
) -> collections.abc.Callable[
    [collections.abc.Callable[_P, collections.abc.AsyncGenerator[_T, None]]],
    collections.abc.Callable[_P, collections.abc.AsyncGenerator[_T, None]],
]:
    """Wrap a generator function with ``aio_generator_timeout_detector``.

    Args:
        timeout: Per-item timeout. If a single yield takes longer,
            ``on_timeout`` fires. ``None`` or ``0`` disables the per-item
            check, and then, as with an infinite one, each item is read in
            the task of the consumer. On Python 3.12 and later a positive
            one reads in the task of the consumer as well, under
            ``asyncio.timeout``, so a generator that catches its
            cancellation keeps the consumer waiting, as in 4.2.2. On 3.10
            and 3.11, and for a negative one on every version, each item
            is read in a task of its own, and once the timeout fires the
            detector waits at most five seconds for its cancellation, as
            ``aio_generator_timeout_detector`` describes.
        total_timeout: Overall timeout across the whole generator. It is
            checked between items, so a read that never returns needs a
            finite ``timeout``. ``None`` or ``0`` disables it.
        on_timeout: Callback invoked on a timeout; defaults to re-raising.
        **on_timeout_kwargs: Extra keyword arguments passed to ``on_timeout``.

    Returns:
        A decorator that wraps an async-generator function so every call is
        guarded against stalls.
    """

    def _timeout_detector_decorator(
        generator: collections.abc.Callable[
            _P, collections.abc.AsyncGenerator[_T, None]
        ],
    ) -> collections.abc.Callable[
        _P, collections.abc.AsyncGenerator[_T, None]
    ]:
        """Wrap ``generator`` so each call is timeout-guarded."""

        @functools.wraps(generator)
        def wrapper(
            *args: _P.args,
            **kwargs: _P.kwargs,
        ) -> collections.abc.AsyncGenerator[_T, None]:
            """Forward the call to ``aio_generator_timeout_detector``."""
            return aio_generator_timeout_detector(
                generator(*args, **kwargs),
                timeout,
                total_timeout,
                on_timeout,
                **on_timeout_kwargs,
            )

        return wrapper

    return _timeout_detector_decorator
