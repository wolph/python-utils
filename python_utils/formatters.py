"""
This module provides utility functions for formatting strings and dates.

Functions::

    camel_to_underscore: Convert camel case naming to underscore/snake case.
    apply_recursive: Apply a function to all keys in a scope recursively.
    timesince: Return a string representing 'time since', e.g. 3 days ago.
"""

# pyright: reportUnnecessaryIsInstance=false
import collections.abc
import datetime
import typing

from python_utils import _aliases, _messages


def camel_to_underscore(name: str) -> str:
    """Convert camel case style naming to underscore/snake case style naming.

    If there are existing underscores they will be collapsed with the
    to-be-added underscores. Multiple consecutive capital letters will not be
    split except for the last one. A plural ``s`` that ends a word stays with
    the acronym before it.

    >>> camel_to_underscore('SpamEggsAndBacon')
    'spam_eggs_and_bacon'
    >>> camel_to_underscore('Spam_and_bacon')
    'spam_and_bacon'
    >>> camel_to_underscore('Spam_And_Bacon')
    'spam_and_bacon'
    >>> camel_to_underscore('__SpamAndBacon__')
    '__spam_and_bacon__'
    >>> camel_to_underscore('__SpamANDBacon__')
    '__spam_and_bacon__'

    Only a ``str`` can be converted. Anything else raises ``TypeError``:

    >>> camel_to_underscore(b'SpamEggs')
    Traceback (most recent call last):
    ...
    TypeError: expected str, got bytes
    """
    if not isinstance(name, str):
        raise TypeError(f'expected str, got {type(name).__name__}')

    output: list[str] = []
    for i, c in enumerate(name):
        if i > 0:
            pc = name[i - 1]
            if c.isupper() and not pc.isupper() and pc != '_':
                # Uppercase and the previous character isn't upper/underscore?
                # Add the underscore
                output.append('_')
            elif i > 1 and c.islower():
                # Two preceding capitals are enough to mark the boundary:
                # the final capital belongs to the following word. Only a
                # lowercase letter ends an acronym; an underscore or digit
                # after it leaves the acronym whole.
                previous = name[i - 2 : i]
                # A lone ``s`` that ends the word makes the acronym plural
                # (``IDs``, ``URLs``) and does not start a new word.
                plural: bool = c == 's' and not name[i + 1 : i + 2].islower()
                if previous.isalpha() and previous.isupper() and not plural:
                    output.insert(len(output) - 1, '_')

        output.append(c.lower())

    return ''.join(output)


def apply_recursive(
    function: collections.abc.Callable[..., str],
    data: _aliases.OptionalScope = None,
    **kwargs: typing.Any,
) -> _aliases.OptionalScope:
    """
    Apply a function to all keys in a scope recursively.

    Extra keyword arguments are passed on to ``function`` with every key:

    >>> def prefix(key: str, prefix: str = '') -> str:
    ...     return prefix + key
    >>> apply_recursive(prefix, {'spam': {'eggs': 1}}, prefix='x_')
    {'x_spam': {'x_eggs': 1}}

    >>> apply_recursive(camel_to_underscore, {'SpamEggsAndBacon': 'spam'})
    {'spam_eggs_and_bacon': 'spam'}
    >>> apply_recursive(
    ...     camel_to_underscore,
    ...     {
    ...         'SpamEggsAndBacon': {
    ...             'SpamEggsAndBacon': 'spam',
    ...         }
    ...     },
    ... )
    {'spam_eggs_and_bacon': {'spam_eggs_and_bacon': 'spam'}}

    >>> a = {'a_b_c': 123, 'def': {'DeF': 456}}
    >>> b = apply_recursive(camel_to_underscore, a)
    >>> b
    {'a_b_c': 123, 'def': {'de_f': 456}}

    >>> apply_recursive(camel_to_underscore, None)

    A value whose type is exactly ``list`` or ``tuple`` is walked too, and
    comes back as a new ``list`` or ``tuple``. A subclass of them, such as a
    named tuple, is left untouched, because its constructor is not known:

    >>> apply_recursive(camel_to_underscore, {'A': [{'BcD': 1}, ({'E': 2},)]})
    {'a': [{'bc_d': 1}, ({'e': 2},)]}

    A ``dict`` that the data refers to more than once is converted once per
    reference, as in 4.2.2, so ``function`` sees the keys inside it every
    time and the result holds an independent copy in every place:

    >>> shared = {'AbC': 1}
    >>> b = apply_recursive(camel_to_underscore, {'X': shared, 'Y': [shared]})
    >>> b
    {'x': {'ab_c': 1}, 'y': [{'ab_c': 1}]}
    >>> b['x'] is b['y'][0]
    False

    A ``list`` or ``tuple`` that the data refers to more than once is
    converted once, and every reference gets the same result. 4.2.2 returned
    these unchanged, so they were shared there as well, and converting them
    once keeps a structure that shares a list at every level from costing
    twice as much per level. A dict that is shared at every level costs that
    much, as it did in 4.2.2:

    >>> items = [{'AbC': 1}]
    >>> b = apply_recursive(camel_to_underscore, {'X': items, 'Y': items})
    >>> b['x'] is b['y']
    True

    A ``dict`` or a subclass of it, such as ``collections.OrderedDict``,
    comes back as a plain ``dict``. Any other mapping type is returned as it
    is, with its keys unconverted. The walk is recursive, so a dict or a list
    that contains itself, or one nested deeper than the recursion limit, ends
    in ``RecursionError``. A dict inside a dict costs one frame per level.

    Two keys of one dict that convert to the same name raise ``ValueError``,
    because one of the two values would be lost:

    >>> apply_recursive(camel_to_underscore, {'AbC': 1, 'ab_c': 2})
    Traceback (most recent call last):
    ...
    ValueError: keys 'AbC' and 'ab_c' both convert to 'ab_c'
    """
    if data is None:
        return None

    elif isinstance(data, dict):
        return _apply_to_dict(function, data, kwargs, {})
    else:
        return data


#: The converted lists and tuples of one call, by the ``id`` of the original,
#: with the original itself, so that its ``id`` is not reused meanwhile.
_Converted: typing.TypeAlias = dict[int, tuple[typing.Any, typing.Any]]


def _apply_to_dict(
    function: collections.abc.Callable[..., str],
    data: dict[typing.Any, typing.Any],
    kwargs: dict[str, typing.Any],
    converted_sequences: _Converted,
) -> _aliases.Scope:
    """Convert the keys of one dict and walk its values."""
    output: _aliases.Scope = {}
    #: The original key behind every converted key, to name a collision.
    sources: dict[str, typing.Any] = {}
    for key, value in data.items():
        converted: str = function(key, **kwargs)
        if converted in output:
            raise ValueError(
                f'keys {_messages.shown(sources[converted], repr)} and '
                f'{_messages.shown(key, repr)} both convert to '
                f'{_messages.shown(converted, repr)}'
            )

        sources[converted] = key
        # A dict value is walked from here and any other value that is no
        # list or tuple is kept, without a frame in between, so a chain of
        # dicts costs one frame per level, as 4.2.2 did on CPython 3.12.
        kind: type[object] = typing.cast('type[object]', type(value))
        if issubclass(kind, dict):
            output[converted] = _apply_to_dict(
                function, value, kwargs, converted_sequences
            )
        elif kind is list or kind is tuple:
            output[converted] = _apply_to_value(
                function, value, kwargs, converted_sequences
            )
        else:
            output[converted] = value

    return output


def _apply_to_value(
    function: collections.abc.Callable[..., str],
    value: typing.Any,
    kwargs: dict[str, typing.Any],
    converted_sequences: _Converted,
) -> typing.Any:
    """Walk one value of a scope and return it with converted keys.

    Every reference to a dict is walked on its own, as in 4.2.2, so a dict
    that the data refers to twice gives two independent results. A list or
    tuple is walked once per call and its result is shared.
    """
    # The type is compared without narrowing ``value``, so that it stays the
    # untyped value it is.
    kind: type[object] = typing.cast('type[object]', type(value))
    if issubclass(kind, dict):
        return _apply_to_dict(function, value, kwargs, converted_sequences)

    # Only the exact builtin types: the constructor of a subclass, such as a
    # named tuple, is not known.
    if kind is not list and kind is not tuple:
        return value

    known: tuple[typing.Any, typing.Any] | None = converted_sequences.get(
        id(value)
    )
    if known is not None:
        return known[1]

    items: list[typing.Any] = [
        _apply_to_value(function, item, kwargs, converted_sequences)
        for item in value
    ]
    result: typing.Any = items if kind is list else tuple(items)
    converted_sequences[id(value)] = (value, result)
    return result


def timesince(
    dt: datetime.datetime | datetime.timedelta,
    default: str = 'just now',
) -> str:
    """
    Returns string representing 'time since' e.g.
    3 days ago, 5 hours ago etc.

    >>> now = datetime.datetime.now()
    >>> timesince(now)
    'just now'
    >>> timesince(now - datetime.timedelta(seconds=1))
    '1 second ago'
    >>> timesince(now - datetime.timedelta(seconds=2))
    '2 seconds ago'
    >>> timesince(now - datetime.timedelta(seconds=60))
    '1 minute ago'
    >>> timesince(now - datetime.timedelta(seconds=61))
    '1 minute and 1 second ago'
    >>> timesince(now - datetime.timedelta(seconds=62))
    '1 minute and 2 seconds ago'
    >>> timesince(now - datetime.timedelta(seconds=120))
    '2 minutes ago'
    >>> timesince(now - datetime.timedelta(seconds=121))
    '2 minutes and 1 second ago'
    >>> timesince(now - datetime.timedelta(seconds=122))
    '2 minutes and 2 seconds ago'
    >>> timesince(now - datetime.timedelta(seconds=3599))
    '59 minutes and 59 seconds ago'
    >>> timesince(now - datetime.timedelta(seconds=3600))
    '1 hour ago'
    >>> timesince(now - datetime.timedelta(seconds=3601))
    '1 hour and 1 second ago'
    >>> timesince(now - datetime.timedelta(seconds=3602))
    '1 hour and 2 seconds ago'
    >>> timesince(now - datetime.timedelta(seconds=3660))
    '1 hour and 1 minute ago'
    >>> timesince(now - datetime.timedelta(seconds=3661))
    '1 hour and 1 minute ago'
    >>> timesince(now - datetime.timedelta(seconds=3720))
    '1 hour and 2 minutes ago'
    >>> timesince(now - datetime.timedelta(seconds=3721))
    '1 hour and 2 minutes ago'
    >>> timesince(datetime.timedelta(seconds=3721))
    '1 hour and 2 minutes ago'

    A year counts as 365 days and a month as 30 days. Inside a year the
    months stop at eleven, and the days that are left go to the weeks:

    >>> timesince(datetime.timedelta(days=360))
    '11 months and 4 weeks ago'
    """
    if isinstance(dt, datetime.timedelta):
        # A negative timedelta has negative days and positive seconds, so
        # only its size can be described.
        diff = abs(dt)
    else:
        # An aware datetime can only be compared with an aware current time.
        # For a naive datetime `tzinfo` is `None`, which gives local time.
        # A date has no `tzinfo`, and no time to subtract either. It gets
        # the same `TypeError` from the subtraction as it always did.
        now = datetime.datetime.now(getattr(dt, 'tzinfo', None))
        if now.utcoffset() is not None:
            # Two aware datetimes that share a tzinfo subtract by wall clock,
            # which misses a daylight saving change between them. The current
            # time in UTC counts it. Only `now` is converted, because
            # converting `dt` could overflow near `datetime.min` or
            # `datetime.max`.
            now = now.astimezone(datetime.timezone.utc)
        diff = abs(now - dt)

    # Every unit takes its share from what the larger units left over, so a
    # day is never counted twice.
    years: int
    months: int
    weeks: int
    days: int
    years, days = divmod(diff.days, 365)
    # A year of 365 days is twelve months of 30 days and 5 days more. Twelve
    # months would read as a year that is not there yet, so the months stop
    # at eleven and the rest falls to the weeks and days.
    months = min(days // 30, 11)
    days -= months * 30
    weeks, days = divmod(days, 7)

    periods = (
        (years, 'year', 'years'),
        (months, 'month', 'months'),
        (weeks, 'week', 'weeks'),
        (days, 'day', 'days'),
        (diff.seconds / 3600, 'hour', 'hours'),
        (diff.seconds % 3600 / 60, 'minute', 'minutes'),
        (diff.seconds % 60, 'second', 'seconds'),
    )

    output: list[str] = []
    for period, singular, plural in periods:
        int_period = int(period)
        if int_period == 1:
            output.append(f'{int_period} {singular}')
        elif int_period:
            output.append(f'{int_period} {plural}')

    if output:
        return f'{" and ".join(output[:2])} ago'

    return default
