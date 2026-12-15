"""
This module provides utility functions for formatting strings and dates.

Functions::

    camel_to_underscore: Convert camel case naming to underscore/snake case.
    apply_recursive: Apply a function to all keys in a scope recursively.
    timesince: Return a string representing 'time since', e.g. 3 days ago.

An error message writes the keys and values it is about without running
code of the caller, as the error messages of ``converters`` do.
"""

# pyright: reportUnnecessaryIsInstance=false
import collections.abc
import datetime
import itertools
import typing

from python_utils import _aliases, _messages

#: The pattern of ``camel_to_underscore`` is compiled on first use, because
#: importing ``re`` costs more than the rest of this module. The holder has
#: one item, the ``sub`` method of the compiled pattern, or ``None`` until
#: the first ASCII name of three or more characters needs it.
_camel_boundaries_holder: list[typing.Callable[[str, str], str] | None] = [
    None
]


def _compile_camel_boundaries() -> typing.Callable[[str, str], str]:
    """Compile the pattern and keep its ``sub`` method in the holder.

    The pattern finds the places where ``camel_to_underscore`` puts an
    underscore in ASCII text: before an uppercase letter that follows a
    character that is no uppercase letter or underscore, and between two
    uppercase letters that are followed by a lowercase letter, unless that
    is a lone ``s`` that ends the word, which makes the acronym plural.
    """
    import re

    pattern: re.Pattern[str] = re.compile(
        r'(?<=[^A-Z_])(?=[A-Z])|(?<=[A-Z])(?=[A-Z](?:[a-rt-z]|s[a-z]))'
    )
    sub: typing.Callable[[str, str], str] = pattern.sub
    _camel_boundaries_holder[0] = sub
    return sub


def camel_to_underscore(name: str) -> str:
    """Convert camel case style naming to underscore/snake case style naming.

    Existing underscores are preserved, including consecutive ones. No new
    underscore is added immediately after an existing underscore. Consecutive
    capitals stay together except where the final capital starts a new word.
    A plural ``s`` that ends a word stays with the acronym before it.

    >>> camel_to_underscore('SpamEggsAndBacon')
    'spam_eggs_and_bacon'
    >>> camel_to_underscore('Spam_and_bacon')
    'spam_and_bacon'
    >>> camel_to_underscore('Spam_And_Bacon')
    'spam_and_bacon'
    >>> camel_to_underscore('Spam__And__Bacon')
    'spam__and__bacon'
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
    # The type is tested without ``isinstance``, which would ask the value
    # for its ``__class__`` (review R9-ERROR-03).
    if not issubclass(type(name), str):
        raise TypeError(f'expected str, got {_messages.type_name(name)}')

    size: int = len(name)
    if str.islower(name):
        # Without an uppercase letter no underscore goes in, in any text.
        return str.lower(name)
    elif size < 3:
        # The loop of ``_camel_to_underscore`` puts an underscore in text
        # this short only between a first character that is no uppercase
        # letter or underscore and an uppercase second one.
        if size == 2:
            first: str = name[0]
            second: str = name[1]
            if second.isupper() and not first.isupper() and first != '_':
                return f'{first}_{second}'.lower()
        return str.lower(name)
    elif str.isascii(name):
        # ASCII text, the common case, takes the regular expression, which
        # finds the same places as the loop for ASCII text and runs in C.
        # Text beyond ASCII needs the Unicode case rules of the loop.
        boundaries: typing.Callable[[str, str], str] | None
        boundaries = _camel_boundaries_holder[0]
        if boundaries is None:
            boundaries = _compile_camel_boundaries()
        return boundaries('_', name).lower()

    return _camel_to_underscore(name)


def _camel_to_underscore(name: str) -> str:
    """Convert ``name`` character by character, with the Unicode case rules."""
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

        output.append(c)

    return ''.join(output).lower()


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

    A ``dict`` that the data refers to more than once through dicts alone is
    converted once per reference, as in 4.2.2, so ``function`` sees the keys
    inside it every time and the result holds an independent copy in every
    place. Data that shares a dict at every level through dicts alone costs
    twice as much per level, as it did in 4.2.2:

    >>> shared = {'AbC': 1}
    >>> b = apply_recursive(camel_to_underscore, {'X': shared, 'Z': shared})
    >>> b
    {'x': {'ab_c': 1}, 'z': {'ab_c': 1}}
    >>> b['x'] is b['z']
    False

    Everything that the data reaches through a ``list`` or ``tuple``, the
    lists and tuples themselves and every dict inside them, is converted
    once per call. Every reference to it through a list or tuple gets the
    same result, and ``function`` sees the keys inside it once. 4.2.2
    returned these unchanged, so they were shared there as well, and
    converting them once keeps the walk linear in the objects that 4.2.2
    did not walk. A reference through dicts alone still gets its own copy:

    >>> b = apply_recursive(
    ...     camel_to_underscore, {'X': [shared], 'Y': (shared,), 'Z': shared}
    ... )
    >>> b
    {'x': [{'ab_c': 1}], 'y': ({'ab_c': 1},), 'z': {'ab_c': 1}}
    >>> b['x'][0] is b['y'][0], b['x'][0] is b['z']
    (True, False)
    >>> items = [{'AbC': 1}]
    >>> b = apply_recursive(camel_to_underscore, {'X': items, 'Y': items})
    >>> b['x'] is b['y']
    True

    A ``dict`` or a subclass of it, such as ``collections.OrderedDict``,
    comes back as a plain ``dict``. Any other mapping type is returned as it
    is, with its keys unconverted. The walk is recursive, so a dict or a list
    that contains itself, or one nested deeper than the recursion limit, ends
    in ``RecursionError``. A dict inside a dict costs one frame per level.
    A list is walked with the items that it holds when its walk begins, so
    items that ``function`` adds to it meanwhile are not converted.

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
        return _apply_to_dict(function, data, kwargs, {}, False)
    else:
        return data


#: The converted values of one call that are shared by every reference, by
#: the ``id`` of the original, with the original itself, so that its ``id``
#: is not reused meanwhile.
_Converted: typing.TypeAlias = dict[int, tuple[typing.Any, typing.Any]]


def _apply_to_dict(
    function: collections.abc.Callable[..., str],
    data: dict[typing.Any, typing.Any],
    kwargs: dict[str, typing.Any],
    converted: _Converted,
    shared: bool,
) -> _aliases.Scope:
    """Convert the keys of one dict and walk its values.

    ``shared`` tells that the dict was reached through a list or tuple. Its
    result is then kept in ``converted`` and every later reference through
    a list or tuple gets the same one. A dict reached through dicts alone is
    walked once per reference, as in 4.2.2.
    """
    if shared:
        known: tuple[typing.Any, typing.Any] | None = converted.get(id(data))
        if known is not None:
            result: _aliases.Scope = known[1]
            return result

    output: _aliases.Scope = {}
    insert: typing.Callable[[str, typing.Any], typing.Any] = output.setdefault
    #: The number of entries that ``output`` holds after this key.
    size: int = 0
    for key, value in data.items():
        # Without keyword arguments the plain call is cheaper than
        # unpacking an empty dict for every key.
        name: str = function(key, **kwargs) if kwargs else function(key)
        # A dict value is walked from here and any other value that is no
        # list or tuple is kept, without a frame in between, so a chain of
        # dicts costs one frame per level, as 4.2.2 did on CPython 3.12.
        # The type is read once, and a plain dict skips the subclass test.
        item: typing.Any = value
        kind: type[object] = type(typing.cast(object, item))
        if kind is dict:
            item = _apply_to_dict(function, item, kwargs, converted, shared)
        elif kind is list or kind is tuple:
            item = _apply_to_sequence(function, item, kwargs, converted)
        elif issubclass(kind, dict):
            item = _apply_to_dict(function, item, kwargs, converted, shared)

        # The insertion itself finds a collision: the result does not grow.
        # So every key is hashed once, as in 4.2.2, and a key that
        # ``items`` gives twice counts twice (review CVF-R11-02). A counter
        # is cheaper than ``enumerate`` here.
        existing: typing.Any = insert(name, item)
        size += 1  # noqa: SIM113 - a counter is cheaper than enumerate here
        if len(output) != size:
            raise _collision(output, data, existing, name, key)

    # Kept only once the walk is complete, so a dict that contains itself
    # still ends in ``RecursionError``.
    if shared:
        converted[id(data)] = (data, output)
    return output


def _collision(
    output: _aliases.Scope,
    data: dict[typing.Any, typing.Any],
    existing: object,
    name: object,
    key: object,
) -> ValueError:
    """Return the error for ``key``, which converts to a key in ``output``.

    Every key that ``data.items()`` gave before ``key`` made one entry of
    ``output``, in the same order, so the source key of an entry is the key
    of ``data`` at the same position. They are read again only here, which
    keeps a list of source keys out of the walk.

    The entry that ``name`` collided with is found without hashing or
    comparing ``name`` with its own code, which could raise in place of
    this error (review CVF-R10-02): it holds the value object
    ``existing``. When more entries hold that object, the one whose key is
    the same plain ``str`` text as ``name`` is taken, but only when every
    key of those entries and ``name`` are plain ``str``: a key of another
    type can equal ``name`` by its own code, and the lookup may have
    matched that key instead (review CVF-R13-03). A key that cannot be
    told that way is not named, and the generic message is used.
    """
    candidates: list[int] = [
        index
        for index, stored in enumerate(output.values())
        if stored is existing
    ]
    if len(candidates) > 1:
        keys: list[object] = list(output)
        candidates = (
            [index for index in candidates if _same_text(keys[index], name)]
            if type(name) is str
            and all(type(keys[index]) is str for index in candidates)
            else []
        )

    # A dict gives the same items again. An ``items`` of a subclass that
    # gives fewer leaves the source unnamed.
    entry: tuple[object, object] | None = (
        next(itertools.islice(data.items(), candidates[0], None), None)
        if len(candidates) == 1
        else None
    )
    if entry is not None:
        return ValueError(
            f'keys {_messages.shown(entry[0])} and '
            f'{_messages.shown(key)} both convert to '
            f'{_messages.shown(name)}'
        )
    return ValueError(
        f'key {_messages.shown(key)} converts to {_messages.shown(name)}, '
        'as an earlier key does'
    )


def _same_text(first: object, second: object) -> bool:
    """Tell whether two keys are the same key of a dict, without their code.

    Only for two plain ``str`` does the dict compare the text, which
    ``str.__eq__`` repeats. A str subclass can hash and compare as other
    text than it holds, so equal text does not tell that the dict took it
    for the same key (review CVF-R12-04).
    """
    return (
        type(first) is str
        and type(second) is str
        and str.__eq__(first, second)
    )


def _apply_to_sequence(
    function: collections.abc.Callable[..., str],
    sequence: list[typing.Any] | tuple[typing.Any, ...],
    kwargs: dict[str, typing.Any],
    converted: _Converted,
) -> list[typing.Any] | tuple[typing.Any, ...]:
    """Convert the dicts inside a ``list`` or ``tuple``, once per call.

    Everything reached through a list or tuple is converted once and its
    result is shared by every reference, so the walk is linear in the
    objects that 4.2.2 did not walk at all.
    """
    known: tuple[typing.Any, typing.Any] | None = converted.get(id(sequence))
    if known is not None:
        result: list[typing.Any] | tuple[typing.Any, ...] = known[1]
        return result

    items: list[typing.Any] = []
    # The items as they are now: a function that adds items to the list
    # while its keys are converted cannot make the walk go on without end.
    # A tuple is its own snapshot.
    for item in tuple(sequence):
        # The type is compared without narrowing ``item``, so that it stays
        # the untyped value it is.
        if issubclass(type(item), dict):
            items.append(
                _apply_to_dict(function, item, kwargs, converted, True)
            )
        # Only the exact builtin types: the constructor of a subclass, such
        # as a named tuple, is not known.
        elif type(item) is list or type(item) is tuple:
            items.append(
                _apply_to_sequence(
                    function, typing.cast(typing.Any, item), kwargs, converted
                )
            )
        else:
            items.append(item)

    output: list[typing.Any] | tuple[typing.Any, ...] = (
        items if type(sequence) is list else tuple(items)
    )
    # Kept only once the walk is complete, so a list that contains itself
    # still ends in ``RecursionError``.
    converted[id(sequence)] = (sequence, output)
    return output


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
    # day is never counted twice. The days and seconds of a timedelta are
    # ints, so ``divmod`` gives every count as an int.
    years: int
    months: int
    weeks: int
    days: int
    years, days = divmod(diff.days, 365)
    # A year of 365 days is twelve months of 30 days and 5 days more. Twelve
    # months would read as a year that is not there yet, so the months stop
    # at eleven and the rest falls to the weeks and days.
    months, days = divmod(days, 30)
    if months > 11:
        months = 11
        days += 30
    weeks, days = divmod(days, 7)
    hours: int
    minutes: int
    seconds: int
    hours, seconds = divmod(diff.seconds, 3600)
    minutes, seconds = divmod(seconds, 60)

    periods = (
        (years, 'year', 'years'),
        (months, 'month', 'months'),
        (weeks, 'week', 'weeks'),
        (days, 'day', 'days'),
        (hours, 'hour', 'hours'),
        (minutes, 'minute', 'minutes'),
        (seconds, 'second', 'seconds'),
    )

    # Only the two largest units are written, so the walk stops there.
    output: list[str] = []
    for period, singular, plural in periods:
        if period == 1:
            output.append(f'1 {singular}')
        elif period:
            output.append(f'{period} {plural}')
        else:
            continue
        if len(output) == 2:
            break

    if output:
        return f'{" and ".join(output)} ago'

    return default
