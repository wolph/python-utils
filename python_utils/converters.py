"""
This module provides utility functions for type conversion.

Functions::

    to_int: Convert a string to an integer with optional regexp matching.
    to_float: Convert a string to a float with optional regexp matching.
    to_unicode: Convert objects to Unicode strings.
    to_str: Convert objects to byte strings.
    scale_1024: Scale a number down to a suitable size (powers of 1024).
    remap: Remap a value from one range to another.

An error message writes the value it is about without running code of the
caller: builtin numbers, text and bytes as their ``repr`` writes them, a
``Decimal``, a ``Fraction`` and the ``datetime`` types from their stored
fields, a list, tuple or dict at most two levels deep, eight items per
level and 200 characters in all, and anything else as
``<QualName object>``.
"""

# Ignoring all mypy errors because mypy doesn't understand many modern typing
# constructs... please, use pyright instead if you can.
from __future__ import annotations

import abc
import decimal
import math
import numbers
import operator
import re
import sys
import typing
import weakref

from python_utils import _aliases, _messages

#: Numeric type variable for ``remap`` (any ``int``, ``float`` or ``Decimal``).
_TN = typing.TypeVar('_TN', bound=_aliases.DecimalNumber)

#: Accepted ``regexp`` for ``to_int``/``to_float``: a compiled pattern, a
#: pattern string, ``True`` for the built-in digit pattern, or ``None``.
_RegexpType: typing.TypeAlias = (
    re.Pattern[str] | str | typing.Literal[True] | None
)


#: What ``_search_empty`` returns for input the pattern cannot search.
_NOT_SEARCHED: object = object()


def _search_empty(regexp: typing.Any, input_: object) -> object:
    """Search empty text with ``regexp`` and return what the search returns.

    4.2.2 did not search empty input, so the conversion decided about it.
    Empty input that the pattern cannot search, such as ``b''`` with a
    pattern of text, still goes to the conversion: the search raises
    ``TypeError`` and ``_NOT_SEARCHED`` is returned. Only the search itself
    can tell, because the ``pattern`` of a search object that is no
    compiled pattern says nothing about what it accepts (review CVF-R8-02).
    """
    try:
        return regexp.search(input_)
    except TypeError:
        return _NOT_SEARCHED


def _is_text(input_: object) -> bool:
    """Tell whether ``input_`` is ``str`` or ``bytes``.

    The converters annotate their input as ``str``, but other types reach
    them, so the test takes a plain ``object``.
    """
    # Plain text, the common case, skips the test of the class tree.
    return type(input_) is str or issubclass(type(input_), (str, bytes))


#: What ``to_int`` picks from text that the pattern does not match.
_NO_MATCH: typing.Any = object()


def _match_value(match: typing.Any) -> typing.Any:
    """Return the part of a match that ``to_int`` converts.

    That is the last group of the match, or the whole match without groups
    or when the last group took no part, which is ``None``. ``to_int``
    repeats these steps for non-empty input, because a call costs more
    than they take.
    """
    groups: tuple[str | None, ...] = match.groups()
    last: str | None = groups[-1] if groups else None
    return match.group(0) if last is None else last


def _int_empty_input(regexp: typing.Any, input_: object) -> typing.Any:
    """Return what ``to_int`` converts for empty input.

    Empty text is searched, and gives ``_NO_MATCH`` without a match. Empty
    input that is no text or that the pattern cannot search is converted
    as it is, because 4.2.2 did not search empty input, so the conversion
    decided.
    """
    if not _is_text(input_):
        return input_

    match: object = _search_empty(regexp, input_)
    if match is _NOT_SEARCHED:
        return input_
    elif not match:
        return _NO_MATCH
    else:
        return _match_value(match)


def to_int(
    input_: str | None = None,
    default: int = 0,
    exception: _aliases.ExceptionsType = (
        ValueError,
        TypeError,
        OverflowError,
    ),
    regexp: _RegexpType = None,
) -> int:
    r"""
    Convert the given input to an integer or return default.

    When trying to convert the exceptions given in the exception parameter
    are automatically caught and the default will be returned. By default
    these are ``ValueError``, ``TypeError`` and ``OverflowError``, so an
    infinity gives the default as well. A tuple passed by the caller is used
    as given.

    The regexp parameter allows for a regular expression to find the digits
    in a string.
    When True it will automatically match any digit in the string.
    When a (regexp) object (has a search method) is given, that will be used.
    WHen a string is given, re.compile will be run over it first

    The last group of the regexp will be used as value. A regexp without a
    group uses the whole match, and so does a last group that took no part in
    the match:

    >>> to_int('12', regexp=r'(\d+)|(a)', default=-1)
    12

    With ``regexp=True`` only the first run of digits is used. A sign, a
    decimal point and an exponent are not part of it, so the result can differ
    from the same call without a regexp.

    ``regexp=True`` and a pattern string search ``str`` input. A compiled
    ``bytes`` pattern, such as ``re.compile(rb'(\d+)')``, searches
    ``bytes``, and also ``bytearray`` and ``memoryview``. Other input cannot
    be searched: the search raises ``TypeError``, which the default
    ``exception`` tuple turns into the default. An empty ``str`` or
    ``bytes`` that the regexp cannot search, such as ``b''`` with
    ``regexp=True``, is converted as it is, as in 4.2.2, so ``int()`` and
    the ``exception`` tuple decide. The search itself tells whether it can
    search an empty ``str`` or ``bytes``: it is called once and raises
    ``TypeError`` when it cannot. 4.2.2 did not search empty input at all,
    so a search object of your own is now called once for an empty ``str``
    or ``bytes``. This holds whenever the search object is truthy. A
    pattern string, ``''`` included, is compiled first, and a compiled
    pattern always is, so ``regexp=''`` searches. Other empty input, such
    as ``None`` or an empty ``bytearray``, and any input with a search
    object of your own whose ``bool()`` is false are converted without a
    search, as in 4.2.2. A ``str`` or ``bytes`` in which the regexp finds
    nothing gives the default, even when the string as a whole is a number.
    Other input without a match, such as a ``bytearray``, is converted as a
    whole, as in 4.2.2:

    >>> to_int('42', regexp=r'id=(\d+)', default=-1)
    -1

    CPython refuses to convert a string of more than
    ``sys.get_int_max_str_digits()`` digits, 4300 unless it was changed, and
    raises ``ValueError``. Such a string therefore gives the default, although
    it is a valid integer. A ``decimal.Decimal`` with a huge exponent is
    converted exactly, digit by digit, which takes long:
    ``to_int(decimal.Decimal('1E+999999'))`` builds an int of a million
    digits and needs several seconds for it.

    >>> to_int('abc')
    0
    >>> to_int('1')
    1
    >>> to_int('')
    0
    >>> to_int()
    0
    >>> to_int('abc123')
    0
    >>> to_int('123abc')
    0
    >>> to_int('abc123', regexp=True)
    123
    >>> to_int('123abc', regexp=True)
    123
    >>> to_int('abc123abc', regexp=True)
    123
    >>> to_int('abc123abc456', regexp=True)
    123
    >>> to_int('abc123', regexp=re.compile(r'(\d+)'))
    123
    >>> to_int('123abc', regexp=re.compile(r'(\d+)'))
    123
    >>> to_int('abc123abc', regexp=re.compile(r'(\d+)'))
    123
    >>> to_int('abc123abc456', regexp=re.compile(r'(\d+)'))
    123
    >>> to_int('abc123', regexp=r'(\d+)')
    123
    >>> to_int('123abc', regexp=r'(\d+)')
    123
    >>> to_int('abc', regexp=r'(\d+)')
    0
    >>> to_int('abc123abc', regexp=r'(\d+)')
    123
    >>> to_int('abc123abc456', regexp=r'(\d+)')
    123
    >>> to_int('1234', default=1)
    1234
    >>> to_int('abc', default=1)
    1
    >>> to_int('abc123', regexp=r'\d+')
    123
    >>> to_int('-5'), to_int('-5', regexp=True)
    (-5, 5)
    >>> to_int('1e3'), to_int('1e3', regexp=True)
    (0, 1)
    >>> to_int(123), to_int(123, regexp=True)
    (123, 0)
    >>> to_int(float('inf'), default=-1)
    -1
    >>> to_int('abc', regexp=123)
    Traceback (most recent call last):
    ...
    TypeError: unknown argument for regexp parameter: 123
    """
    # The search object, typed loosely, because the type of ``regexp`` is
    # tested without ``isinstance``, which would ask a caller's object for
    # its ``__class__`` (review R9-ERROR-03).
    pattern: typing.Any = regexp
    if regexp is None:
        # The common case needs none of the checks below.
        pass
    elif regexp is True:
        pattern = re.compile(r'(\d+)')
    elif issubclass(type(regexp), str):
        pattern = re.compile(regexp)
    elif hasattr(regexp, 'search'):
        pass
    else:
        shown: str = _messages.shown(regexp)
        raise TypeError(f'unknown argument for regexp parameter: {shown}')

    try:
        picked: typing.Any
        match: typing.Any
        if not pattern:
            picked = input_
        elif not input_:
            picked = _int_empty_input(pattern, input_)
        elif match := pattern.search(input_):
            # The steps of ``_match_value``, inlined for the common case.
            groups: tuple[str | None, ...] = match.groups()
            last: str | None = groups[-1] if groups else None
            picked = match.group(0) if last is None else last
        else:
            # Any falsy result is a miss, as in 4.2.2, so a search object
            # may report one with ``False`` as well as with ``None``. Input
            # that is no text, such as a ``bytearray``, is converted as it
            # is, as in 4.2.2.
            picked = _NO_MATCH if _is_text(input_) else input_

        if picked is _NO_MATCH or picked is None:
            return default
        else:
            return int(picked)
    except exception:
        return default


def to_float(
    input_: str,
    default: _aliases.Number = 0,
    exception: _aliases.ExceptionsType = (
        ValueError,
        TypeError,
        OverflowError,
    ),
    regexp: _RegexpType = None,
) -> _aliases.Number:
    r"""
    Convert the given `input_` to a float or return default.

    When trying to convert the exceptions given in the exception parameter
    are automatically caught and the default will be returned. By default
    these are ``ValueError``, ``TypeError`` and ``OverflowError``, so an int
    beyond the float range gives the default as well. A tuple passed by the
    caller is used as given. The default is the int ``0``, so a failed
    conversion returns an ``int`` unless a float is passed as default.

    The regexp parameter allows for a regular expression to find the digits
    in a string.
    When True it will automatically match any digit in the string.
    When a (regexp) object (has a search method) is given, that will be used.
    When a string is given, re.compile will be run over it first

    The first group of the regexp will be used as value. A regexp without a
    group uses the whole match, and so does a first group that took no part
    in the match:

    >>> to_float('12', regexp=r'(a)?\d+', default=-1)
    12.0

    With ``regexp=True`` only the first run of digits is used, with the
    decimal part that follows it. A sign, a leading decimal point and an
    exponent are not part of it, so the result can differ from the same call
    without a regexp.

    ``regexp=True`` and a pattern string search ``str`` input. A compiled
    ``bytes`` pattern, such as ``re.compile(rb'(\d+)')``, searches
    ``bytes``, and also ``bytearray`` and ``memoryview``. Other input cannot
    be searched: the search raises ``TypeError``, which the default
    ``exception`` tuple turns into the default. A ``str`` or ``bytes`` in
    which the regexp finds nothing gives the default, even when the string
    as a whole is a number. Other input without a match, such as a
    ``bytearray``, is converted as a whole, as in 4.2.2:

    >>> to_float('inf'), to_float('inf', regexp=True)
    (inf, 0)

    >>> to_float('abc')
    0
    >>> to_float('abc', default=0.0)
    0.0
    >>> to_float('abc1.5', regexp=r'\d+\.\d+')
    1.5
    >>> to_float('a1b2', regexp=r'(\d)\D(\d)')
    1.0
    >>> to_float('-1.5'), to_float('-1.5', regexp=True)
    (-1.5, 1.5)
    >>> to_float('.5'), to_float('.5', regexp=True)
    (0.5, 5.0)
    >>> to_float('1e3'), to_float('1e3', regexp=True)
    (1000.0, 1.0)
    >>> to_float(1.5), to_float(1.5, regexp=True)
    (1.5, 0)
    >>> to_float(10**400, default=-1)
    -1
    >>> '%.2f' % to_float('abc')
    '0.00'
    >>> '%.2f' % to_float('1')
    '1.00'
    >>> '%.2f' % to_float('abc123.456', regexp=True)
    '123.46'
    >>> '%.2f' % to_float('abc123', regexp=True)
    '123.00'
    >>> '%.2f' % to_float('abc0.456', regexp=True)
    '0.46'
    >>> '%.2f' % to_float('abc123.456', regexp=re.compile(r'(\d+\.\d+)'))
    '123.46'
    >>> '%.2f' % to_float('123.456abc', regexp=re.compile(r'(\d+\.\d+)'))
    '123.46'
    >>> '%.2f' % to_float('abc123.46abc', regexp=re.compile(r'(\d+\.\d+)'))
    '123.46'
    >>> '%.2f' % to_float('abc123abc456', regexp=re.compile(r'(\d+(\.\d+|))'))
    '123.00'
    >>> '%.2f' % to_float('abc', regexp=r'(\d+)')
    '0.00'
    >>> '%.2f' % to_float('abc123', regexp=r'(\d+)')
    '123.00'
    >>> '%.2f' % to_float('123abc', regexp=r'(\d+)')
    '123.00'
    >>> '%.2f' % to_float('abc123abc', regexp=r'(\d+)')
    '123.00'
    >>> '%.2f' % to_float('abc123abc456', regexp=r'(\d+)')
    '123.00'
    >>> '%.2f' % to_float('1234', default=1)
    '1234.00'
    >>> '%.2f' % to_float('abc', default=1)
    '1.00'
    >>> '%.2f' % to_float('abc', regexp=123)
    Traceback (most recent call last):
    ...
    TypeError: unknown argument for regexp parameter
    """
    # The search object, typed loosely, as in ``to_int``.
    pattern: typing.Any = regexp
    if regexp is None:
        # The common case needs none of the checks below.
        pass
    elif regexp is True:
        pattern = re.compile(r'(\d+(\.\d+|))')
    elif issubclass(type(regexp), str):
        pattern = re.compile(regexp)
    elif hasattr(regexp, 'search'):
        pass
    else:
        raise TypeError('unknown argument for regexp parameter')

    try:
        if pattern:
            match: re.Match[str] | None = pattern.search(input_)
            # Any falsy result is a miss, as in 4.2.2, so a search object
            # may report one with ``False`` as well as with ``None``.
            if not match:
                # The caller asked for the pattern, so text without it is
                # not converted as a whole. Other input that the pattern
                # can search, such as a ``bytearray``, is converted as it
                # is, as in 4.2.2.
                if _is_text(input_):
                    return default
            else:
                # A pattern without a capture group has no first group, so
                # the whole match is the value. The same goes for a first
                # group that took no part in the match, which is ``None``.
                first: str | None = match.group(1) if match.groups() else None
                input_ = match.group(0) if first is None else first
        return float(input_)
    except exception:
        return default


def to_unicode(
    input_: _aliases.StringTypes,
    encoding: str = 'utf-8',
    errors: str = 'replace',
) -> str:
    """Convert objects to unicode, if needed decodes string with the given
    encoding and errors settings.

    :rtype: str

    >>> to_unicode(b'a')
    'a'
    >>> to_unicode('a')
    'a'
    >>> to_unicode('a')
    'a'
    >>> class Foo(object):
    ...     __str__ = lambda s: 'a'
    >>> to_unicode(Foo())
    'a'
    >>> to_unicode(Foo)
    "<class 'python_utils.converters.Foo'>"

    A ``bytearray`` or ``memoryview`` is decoded like the ``bytes`` it holds:

    >>> to_unicode(bytearray(b'12'))
    '12'
    """
    # The common cases skip the checks below: ``str()`` of a plain ``str``
    # is the same object, and a plain number is never bytes-like. The
    # annotation names text, but any object arrives here. The types are
    # compared by identity, because hashing a type, as a set lookup would,
    # runs the code of its metaclass (review CVF-R9-3).
    value: typing.Any = input_
    if type(input_) is str:
        return input_
    elif type(input_) is bytes:
        return input_.decode(encoding, errors)
    elif type(value) is int or type(value) is float:
        return str(value)
    elif isinstance(input_, bytes):
        input_ = input_.decode(encoding, errors)
    elif issubclass(type(value), (bytearray, memoryview)):
        # The bytes-like types of C13 are told by the type itself, so an
        # object whose ``__class__`` claims one is written with ``str()``,
        # as in 4.2.2 (review CVF-R11-06).
        input_ = bytes(value).decode(encoding, errors)
    else:
        input_ = str(input_)
    return input_


def to_str(
    input_: _aliases.StringTypes,
    encoding: str = 'utf-8',
    errors: str = 'replace',
) -> bytes:
    """Convert objects to string, encodes to the given encoding.

    :rtype: bytes

    >>> to_str('a')
    b'a'
    >>> to_str('a')
    b'a'
    >>> to_str(b'a')
    b'a'
    >>> class Foo(object):
    ...     __str__ = lambda s: 'a'
    >>> to_str(Foo())
    b'a'
    >>> to_str(Foo)
    b"<class 'python_utils.converters.Foo'>"

    A ``bytearray`` or ``memoryview`` gives the ``bytes`` it holds:

    >>> to_str(bytearray(b'12'))
    b'12'
    """
    # The common cases skip the checks below: a plain ``bytes`` is returned
    # as it is, and a plain ``str`` or number is encoded as text. The types
    # are compared by identity, as in ``to_unicode``.
    value: typing.Any = input_
    if type(input_) is bytes:
        return input_
    elif type(input_) is str:
        return input_.encode(encoding, errors)
    elif type(value) is int or type(value) is float:
        return str(value).encode(encoding, errors)
    elif issubclass(type(value), (bytearray, memoryview)):
        # Told by the type itself, as in ``to_unicode`` (review CVF-R11-06).
        return bytes(value)

    if not isinstance(input_, bytes):
        if not hasattr(input_, 'encode'):
            input_ = str(input_)

        input_ = input_.encode(encoding, errors)
    return input_


#: The descriptors of ``type`` that read the method resolution order and the
#: namespace of a class, which no metaclass can intercept.
#: The getters of ``type.__mro__`` and ``type.__dict__``, bound once. They
#: read the class itself, never through its metaclass.
_type_mro: typing.Callable[[type[object]], tuple[type[object], ...]] = (
    type.__dict__['__mro__'].__get__
)
_NamespaceOf: typing.TypeAlias = typing.Callable[
    [type[object]], typing.Mapping[str, object]
]
_type_namespace: _NamespaceOf = type.__dict__['__dict__'].__get__
#: The getter of ``type.__name__``, which reads the name the class was made
#: with.
_type_name: typing.Callable[[type[object]], str] = type.__dict__[
    '__name__'
].__get__
#: The descriptor of ``type.__flags__``, or ``None`` on an interpreter
#: without it, and the flag of a class made at run time,
#: ``Py_TPFLAGS_HEAPTYPE``, whose namespace can hold a key of a ``str``
#: subclass. CPython and PyPy set it alike. Without the descriptor every
#: class is scanned as one made at run time (review CVF-R20-02).
_TYPE_FLAGS: typing.Any = vars(type).get('__flags__')
_HEAP_TYPE: int = 1 << 9


def _built_in(base: type[object]) -> bool:
    """Tell whether a class is built into the interpreter or an extension.

    Such a class refuses new attributes, so its namespace holds the exact
    ``str`` keys it was built with.
    """
    return _TYPE_FLAGS is not None and not (
        _TYPE_FLAGS.__get__(base) & _HEAP_TYPE
    )


#: The classes whose namespaces hold only exact ``str`` keys, by their
#: ``id``, each held by a weak reference and compared by identity, so it is
#: neither hashed through its metaclass nor kept alive (review CVF-R20-05).
#: ``setattr`` on a class stores an exact ``str``, so a class keeps the
#: verdict for its life. The cache is emptied when it holds
#: ``_EXACT_KEYS_LIMIT`` classes.
_EXACT_KEYS: dict[int, weakref.ref[type[object]]] = {}
_EXACT_KEYS_LIMIT: int = 256


def _exact_keys(base: type[object]) -> bool:
    """Tell whether every key of the namespace of ``base`` is an exact str.

    Only then can a name be looked up there without running the ``__eq__``
    of a key of a ``str`` subclass (review CVF-FINAL-01). The keys of a
    class made at run time are read one by one once, and the verdict is
    kept for the class, which makes the test of an ``IntEnum`` or another
    class of ordinary use about as fast as a lookup.
    """
    reference: weakref.ref[type[object]] | None = _EXACT_KEYS.get(id(base))
    if reference is not None and reference() is base:
        return True
    if not _built_in(base) and not all(
        type(key) is str for key in _type_namespace(base)
    ):
        return False

    key: int = id(base)

    def forget(reference: weakref.ref[type[object]]) -> None:
        # The class is gone, so no other class has its ``id`` yet. An
        # entry dropped from a full cache takes its callback with it.
        _EXACT_KEYS.pop(key, None)

    if len(_EXACT_KEYS) >= _EXACT_KEYS_LIMIT:
        _EXACT_KEYS.clear()
    _EXACT_KEYS[key] = weakref.ref(base, forget)
    return True


#: For each name of a special method, those of ``int``, ``float``, ``bool``
#: and ``object`` that have it in their own namespace, which cannot change.
_BUILT_IN_DEFINERS: dict[str, tuple[type[object], ...]] = {}

#: The classes built into the interpreter or an extension whose classes in
#: the method resolution order all hold only exact ``str`` keys, by their
#: ``id``, compared by identity. Such a class refuses a new ``__bases__``,
#: so its order and the verdict hold for its life, and it is never freed,
#: so the reference keeps nothing alive that would go. The cache is emptied
#: when it holds ``_EXACT_ORDERS_LIMIT`` classes.
_EXACT_ORDERS: dict[int, type[object]] = {}
_EXACT_ORDERS_LIMIT: int = 256


def _type_defines(kind: type[object], name: str) -> bool:
    """Tell whether instances of ``kind`` have the special method ``name``.

    Python looks a special method up in the namespaces of the classes in the
    method resolution order, never through the metaclass, and so does this
    test. ``hasattr`` on the class would run a ``__getattr__`` or
    ``__getattribute__`` of the caller's metaclass (review R9-ERROR-03).
    Whether a class defines the name does not depend on where in the order
    it does, so ``int``, ``float``, ``bool`` and ``object`` are asked first,
    with ``issubclass`` on those of them that define it: with an exact
    ``type`` as the class, ``issubclass`` walks the order in C by identity
    and asks nothing of the metaclass of ``kind``. An ``IntEnum`` or another
    ``int`` subclass is answered by ``int`` without reading its own
    namespace (review CVF-R20-02). A class built into the interpreter or an
    extension, such as ``numpy.int64``, is then looked up directly once its
    classes were found to hold exact ``str`` keys only (``_EXACT_ORDERS``).
    """
    definers: tuple[type[object], ...] | None = _BUILT_IN_DEFINERS.get(name)
    if definers is None:
        definers = _built_in_definers(name)
    if issubclass(kind, definers):
        return True

    mro: tuple[type[object], ...] = _type_mro(kind)
    base: type[object]
    if _EXACT_ORDERS.get(id(kind)) is kind or _exact_order(kind, mro):
        # A loop that stops at the first match is faster than ``any()``.
        found: bool = False
        for base in mro:
            if name in _type_namespace(base):
                found = True
                break
        return found

    for base in mro:
        if base is int or base is float or base is bool or base is object:
            continue
        namespace: typing.Mapping[str, object] = _type_namespace(base)
        if (
            name in namespace
            if _exact_keys(base)
            else _has_name(namespace, name)
        ):
            return True

    return False


def _built_in_definers(name: str) -> tuple[type[object], ...]:
    """Find and keep the built-in number bases that define ``name``."""
    definers: tuple[type[object], ...] = tuple(
        base
        for base in (int, float, bool, object)
        if name in _type_namespace(base)
    )
    _BUILT_IN_DEFINERS[name] = definers
    return definers


def _exact_order(kind: type[object], mro: tuple[type[object], ...]) -> bool:
    """Tell, and keep, whether a built-in class has an order of exact keys.

    Only a class built into the interpreter or an extension qualifies,
    because the order of a class made at run time can change through
    ``__bases__``, and PyPy gives a new ``__mro__`` tuple on every read, so
    the order cannot be told by identity either.
    """
    if not _built_in(kind) or not all(_exact_keys(base) for base in mro):
        return False

    if len(_EXACT_ORDERS) >= _EXACT_ORDERS_LIMIT:
        _EXACT_ORDERS.clear()
    _EXACT_ORDERS[id(kind)] = kind
    return True


def _has_name(namespace: typing.Iterable[object], name: str) -> bool:
    """Tell whether the namespace of a class made at run time has ``name``.

    A lookup would run the ``__eq__`` of a key of a ``str`` subclass with
    the hash of ``name`` (review CVF-FINAL-01). The keys are compared as
    text instead, with ``str.__eq__``, which a subclass cannot override. A
    key of a ``str`` subclass counts only when it hashes and compares as
    ``str`` does (``_plain_text_key``), so a ``__float__`` stored under it
    counts, as it does for Python, which installs it by a lookup with that
    key (review CVF-R20-02). A key with a hash of its own is not found by
    that lookup and does not count (review CVF-R21-03). A key that is no
    ``str`` at all is passed over. A loop that stops at the first match
    takes half the time of ``any()``.
    """
    found: bool = False
    key: object
    for key in namespace:
        if type(key) is str:
            found = key == name
        elif issubclass(type(key), str):
            found = str.__eq__(
                typing.cast(str, key), name
            ) is True and _plain_text_key(typing.cast(str, key))
        if found:
            break

    return found


#: The hash and equality of ``str``, which a key of a ``str`` subclass has
#: to keep to stand for its text in a class namespace.
_STR_SLOTS: dict[str, object] = {
    '__hash__': vars(str)['__hash__'],
    '__eq__': vars(str)['__eq__'],
}


def _plain_text_key(key: str) -> bool:
    """Tell whether a key of a ``str`` subclass hashes and compares as text.

    Python finds a special method in a class namespace by a lookup with the
    plain name, which matches such a key only with the hash of its text and
    an equality that says so. The ``__hash__`` and ``__eq__`` that the
    class of the key would use are read from the namespaces of its classes
    in the order of its classes, without running anything of the key, and
    both have to be those of ``str`` (review CVF-R21-03). When a class in
    that order has a key that is not an exact ``str`` itself, the key does
    not count.
    """
    used: dict[str, object] = {}
    base: type[object]
    for base in reversed(_type_mro(type(key))):
        if not _exact_keys(base):
            return False
        namespace: typing.Mapping[str, object] = _type_namespace(base)
        slot: str
        for slot in _STR_SLOTS:
            if slot in namespace:
                used[slot] = namespace[slot]

    return all(used[slot] is _STR_SLOTS[slot] for slot in _STR_SLOTS)


def _overflow_sign(number: typing.Any, kind: type[object]) -> float:
    """Return ``-1.0`` or ``1.0`` for a number that ``float()`` cannot hold.

    Such a number is not zero. A number with ``__index__`` is an integer,
    and the int it stands for tells its sign without any comparison of the
    number itself (review CVF-R8-01). Anything else is asked with ``<=``,
    the one comparison that 4.2.2 asked of a number.
    """
    if _type_defines(kind, '__index__'):
        return -1.0 if operator.index(number) < 0 else 1.0

    return -1.0 if number <= 0 else 1.0


#: Positive infinity, a module global for the quick path of ``scale_1024``.
_INFINITY: float = math.inf


def _scale_float(
    x: typing.Any, kind: type[object], quick: bool, has_float: bool
) -> float:
    """Convert a number that is no ``numbers.Integral`` for ``scale_1024``.

    The number is converted to ``float`` once, as 4.1.4 did, so a numeric
    type without ``__lt__`` keeps working. A number too large for a float
    counts as infinity with its own sign, and nan raises ``ValueError``.
    ``has_float`` tells whether the class of the number defines
    ``__float__``, which ``scale_1024`` has looked up already, and
    ``quick`` whether the number is of one of the exact number types of the
    standard library.
    """
    number: typing.Any
    if issubclass(kind, decimal.Decimal):
        # A subclass is copied into a plain Decimal from its stored parts,
        # so the nan test and the conversion read the same number and no
        # property of the subclass (review CVF-R9-2 and CVF-R10-01). An
        # exact C Decimal runs only the code of ``decimal``, but the parts
        # of a pure Python one can be of any type (review CVF-R11-03), so
        # it is copied too. ``float()``
        # refuses a signalling nan with an error of its own, so the Decimal
        # is asked first and every nan gets one message.
        number = (
            x
            if kind is decimal.Decimal and not _PURE_DECIMAL
            else _decimal_snapshot(x)
        )
        if number.is_nan():
            raise ValueError('cannot scale nan')
    elif quick or _is_fraction(x):
        # Past the Decimal, the one quick type left is ``Fraction``. Its
        # float and the sign of a number beyond the float range come from
        # its two parts, never from the caller's ``<=`` (review CVF-R10-01)
        # or the ``__int__`` of an int subclass in a slot of an exact
        # Fraction (review CVF-R13-02).
        return _fraction_float(x)
    elif has_float:
        number = x
    else:
        # A number that only knows ``__index__`` has no comparison, so it
        # becomes the int that it stands for first. The type check of
        # ``scale_1024`` guarantees ``__index__`` where ``__float__`` is
        # missing.
        number = operator.index(x)

    exact: float
    try:
        exact = float(number)
    except OverflowError:
        # A number that is too large for a float, such as
        # ``Fraction(10**400)``, counts as infinity with its own sign.
        exact = math.copysign(math.inf, _overflow_sign(number, kind))

    if math.isnan(exact):
        raise ValueError('cannot scale nan')

    return exact


def _fraction_float(number: typing.Any) -> float:
    """Return the float of a Fraction, read from its two parts.

    ``Fraction.__float__`` divides ``int(numerator)`` by
    ``int(denominator)``. The parts are read once and copied into plain
    ints, and the same division of them gives the same float without the
    methods of an int subclass. A quotient beyond the float range is
    infinity with the sign of the numerator.
    """
    parts: _FractionParts = _fraction_slots(number)
    numerator: typing.Any
    denominator: typing.Any
    try:
        numerator = parts[1](number)
        denominator = parts[2](number)
    except AttributeError:
        # A subclass whose ``__new__`` never stored the parts is copied as
        # ``_fraction_copy`` copies it, into a plain Fraction of the current
        # load, whose properties read its parts.
        copy: numbers.Rational = _fraction_copy(number, parts)
        numerator = copy.numerator
        denominator = copy.denominator

    # A plain int, the usual part, is kept without a call to ``_plain_int``.
    if type(numerator) is not int:
        numerator = _plain_int(numerator)
    if type(denominator) is not int:
        denominator = _plain_int(denominator)
    quotient: float
    try:
        quotient = numerator / denominator
    except OverflowError:
        quotient = -_INFINITY if numerator < 0 else _INFINITY
    return quotient


def _prefix_count(n_prefixes: typing.Any) -> int:
    """Return ``n_prefixes`` of ``scale_1024`` as an ``int``.

    A float here would leak into the returned power, which indexes a list
    of prefixes, so only an integer is accepted.
    """
    if type(n_prefixes) is int:
        return n_prefixes

    # A subclass of text with ``__index__`` is still text (review
    # CVF-R11-05), so it is refused before its method is asked, with the
    # cause that ``operator.index`` gives plain text.
    if _is_text_or_bytes(n_prefixes):
        raise _not_a_prefix_count(n_prefixes) from TypeError(
            f"'{_messages.type_name(n_prefixes)}' object cannot be "
            'interpreted as an integer'
        )

    try:
        return operator.index(n_prefixes)
    except TypeError as error:
        raise _not_a_prefix_count(n_prefixes) from error


def _not_a_prefix_count(n_prefixes: object) -> TypeError:
    """Return the error for an ``n_prefixes`` that is no integer."""
    return TypeError(
        f'n_prefixes must be an integer, got {_messages.shown(n_prefixes)}'
    )


def _is_text_or_bytes(value: object) -> bool:
    """Tell by its type whether a value is text or bytes of any kind."""
    return issubclass(type(value), (str, bytes, bytearray))


def _scale_magnitude(
    magnitude: int | float, n_prefixes: int
) -> tuple[float, int]:
    """Scale a finite number that is not negative by its prefix."""
    power: int = 0
    if magnitude:
        # Never below zero: a number under 1 has a negative logarithm, and a
        # negative power would index the prefixes from the wrong end.
        power = max(min(int(math.log(magnitude, 2) / 10), n_prefixes - 1), 0)
        # A logarithm can round a value just below a prefix boundary up to
        # that boundary. Compare with the exact integer power, which for an
        # integer input happens before the input is rounded to float.
        if power and magnitude < 1 << 10 * power:
            power -= 1

    # Int true division rounds the exact quotient once, so an int above the
    # float range still scales. Where ``float(x)`` exists the result is the
    # same, because dividing by a power of two is exact.
    return magnitude / (1 << 10 * power), power


def _scale_exact(
    x: typing.Any, kind: type[object], quick: bool, has_float: bool
) -> int | float:
    """Read the number of ``scale_1024`` once, as an int or a float."""
    exact: int | float
    if kind is int or kind is float:
        # A plain number is told by its exact type, which is much cheaper
        # than the checks for other numbers. Only a float can be nan, and
        # ``math.isnan`` of a large int would overflow.
        if kind is float and math.isnan(x):
            raise ValueError('cannot scale nan')

        exact = x
    elif not quick and _is_instance(x, numbers.Integral):
        # An integer type that is not an ``int``, such as ``numpy.int64``,
        # is as exact as an ``int`` and takes the same path.
        exact = operator.index(x)
    else:
        exact = _scale_float(x, kind, quick, has_float)
    return exact


def _scale_checked(x: typing.Any, n_prefixes: typing.Any) -> tuple[float, int]:
    """Scale any number, with every check that ``scale_1024`` makes."""
    kind: type[object] = typing.cast('type[object]', type(x))
    # The exact number types of the standard library skip the walk over the
    # namespaces of their classes, which costs more than the scaling itself.
    # ``Fraction`` is the class of the cached parts, which a Fraction of
    # another class misses, to be told by ``_is_fraction`` instead.
    fraction: type[object] | None = (
        _fraction_parts[0][0] if _fraction_parts else None
    )
    quick: bool = (
        kind is int
        or kind is float
        or kind is decimal.Decimal
        or kind is fraction
    )
    has_float: bool = quick or _type_defines(kind, '__float__')
    if (not quick and _is_text_or_bytes(x)) or not (
        has_float or _type_defines(kind, '__index__')
    ):
        # Text and bytes are refused by their type, before their methods
        # are asked: a subclass of ``str`` with ``__float__`` is still text
        # (review CVF-R11-05). The four exact number types of ``quick`` are
        # no text and skip the test.
        raise TypeError(f'x must be a number, got {_messages.shown(x)}')

    # ``x`` is read completely before ``n_prefixes``, as in 4.2.2, so a hook
    # of ``n_prefixes`` cannot change the number (review CVF-R10-01). An
    # error of ``x`` waits until ``n_prefixes`` has been checked, so two
    # unusable arguments still raise the error of ``n_prefixes``.
    exact: int | float = 0
    pending: Exception | None = None
    try:
        exact = _scale_exact(x, kind, quick, has_float)
    except Exception as error:
        pending = error

    count: int = _prefix_count(n_prefixes)
    if pending is not None:
        raise pending

    # The size of the number picks the prefix, and the sign goes back on the
    # scaled value, so a negative number scales like its positive twin.
    negative: bool = exact < 0
    magnitude: int | float = -exact if negative else exact
    if magnitude == math.inf:
        # Infinity has no logarithm to pick a prefix with, and dividing it
        # by a large power of 1024 would fail. It takes the largest prefix.
        return exact, max(count - 1, 0)

    scaled: float
    power: int
    scaled, power = _scale_magnitude(magnitude, count)
    return (-scaled if negative else scaled), power


def scale_1024(
    x: _aliases.Number,
    n_prefixes: int,
) -> tuple[_aliases.Number, _aliases.Number]:
    """Scale a number down to a suitable size, based on powers of 1024.

    Returns the scaled number and the power of 1024 used.

    Use to format numbers of bytes to KiB, MiB, etc.

    A prefix is used only when the input reaches its power of 1024. For
    integer inputs, the prefix is chosen before converting the value to float,
    and the division is exact, so an int beyond the float range scales too:

    >>> scale_1024(2**1024, 200)
    (16.0, 102)

    Every ``numbers.Integral`` counts as an integer input, which includes the
    integer scalars of numpy. Any other number is converted to ``float``
    first. Infinity takes the largest prefix, a positive number that rounds
    to ``0.0`` is not scaled, and nan raises ``ValueError``. Such a number
    too large for a ``float`` counts as infinity with its sign, which the
    int of its ``__index__`` gives where it has one, and ``<=`` otherwise.
    An integer input is divided exactly first, and one whose quotient is
    still beyond the float range raises ``OverflowError``, as in 4.2.2. A
    subclass of ``Decimal`` is read as the plain ``Decimal`` it holds:

    >>> scale_1024(float('inf'), 9)
    (inf, 8)
    >>> scale_1024(decimal.Decimal('1E-400'), 9)
    (0.0, 0)
    >>> scale_1024(float('nan'), 9)
    Traceback (most recent call last):
    ...
    ValueError: cannot scale nan

    >>> scale_1024(310, 3)
    (310.0, 0)
    >>> scale_1024(2048, 3)
    (2.0, 1)
    >>> scale_1024(0, 2)
    (0.0, 0)
    >>> scale_1024(0.5, 2)
    (0.5, 0)
    >>> scale_1024(1, 2)
    (1.0, 0)

    A negative number, such as the difference of two sizes, is scaled by its
    size and keeps its sign:

    >>> scale_1024(-2048, 3)
    (-2.0, 1)

    ``n_prefixes`` has to be an integer, because the returned power indexes
    a list of prefixes. A ``float`` raises ``TypeError``:

    >>> scale_1024(2**30, 2.5)
    Traceback (most recent call last):
    ...
    TypeError: n_prefixes must be an integer, got 2.5

    Text and bytes are not numbers here, although ``float()`` can read them.
    They raise ``TypeError``, as does everything else that has neither
    ``__float__`` nor ``__index__``:

    >>> scale_1024('2048', 3)
    Traceback (most recent call last):
    ...
    TypeError: x must be a number, got '2048'
    """
    # ``float()`` also reads text and anything with a buffer, such as
    # ``bytes``. Those are not numbers: a number converts itself, through
    # ``__float__`` or ``__index__``.
    kind: type[object] = type(x)
    if (kind is int or kind is float) and type(n_prefixes) is int:
        # The common case, a plain int or float that is not negative and
        # not infinite, needs none of the checks of ``_scale_checked``. The
        # steps of ``_scale_magnitude`` are repeated here, because a call
        # costs more than this case takes.
        if 0 <= x < 1024:
            # Below the first prefix the power is 0, whatever the logarithm
            # and ``n_prefixes`` say.
            return float(x), 0
        elif 1024 <= x < _INFINITY:
            power: int = max(min(int(math.log(x, 2) / 10), n_prefixes - 1), 0)
            if power and x < 1 << 10 * power:
                power -= 1

            return x / (1 << 10 * power), power

    return _scale_checked(x, n_prefixes)


#: The names of the four bounds of ``remap``, in argument order.
_REMAP_BOUNDS: tuple[str, str, str, str] = (
    'old_min',
    'old_max',
    'new_min',
    'new_max',
)

#: An argument of the float path of ``remap`` after normalisation: an ``int``
#: for every integer type, a plain ``fractions.Fraction`` for every Fraction
#: and a ``float`` for everything else.
_ExactReal: typing.TypeAlias = int | float | numbers.Rational

#: An argument of the Decimal path of ``remap``: a ``Decimal``, or a
#: ``fractions.Fraction`` that is divided out in the context of the arithmetic.
_DecimalOperand: typing.TypeAlias = decimal.Decimal | numbers.Rational


def _is_instance(value: object, class_: type[object]) -> bool:
    """Tell whether ``value`` is an instance of an abstract number class.

    ``numbers.Real`` and ``fractions.Fraction`` have ``abc.ABCMeta`` as their
    metaclass, which remembers every class it has checked in a weak set and
    so hashes the class of ``value``, and compares it on a collision. A
    metaclass of the caller with ``__hash__`` or ``__eq__`` of its own runs
    its code there, which can raise anything (review CVF-R9-4 and
    CVF-R12-02). Such a class is not asked at all. Its classes, read with
    the descriptor of ``type`` and not through the metaclass (review
    CVF-R10-05), are compared with ``class_`` by identity, which finds a
    subclass, and with what the registries of the number classes hold,
    which finds ``int`` for ``numbers.Integral`` and a class registered
    with a number class, see ``_registered``. ``issubclass`` on one of its
    bases is not called either: on a base it has not seen, ``abc.ABCMeta``
    asks every class registered with ``class_``, whose metaclass can run
    code of its own (review CVF-R20-03). A class registered through an
    abstract class of the caller is not found, and neither is any
    registration where ``abc._get_dump`` is missing. A class with a plain
    metaclass is asked with ``issubclass``, as in 4.2.2, which on a class
    it has not seen asks the classes registered with ``class_`` and so can
    call a ``__subclasscheck__`` of one of their metaclasses (review
    CVF-R21-04).
    """
    kind: type[object] = type(value)
    if _plain_metaclass(kind):
        return issubclass(kind, class_)

    mro: tuple[type[object], ...] = _type_mro(kind)
    return any(base is class_ for base in mro) or _registered(mro, class_)


#: The reader of the registry of an abstract class.
_RegistryReader: typing.TypeAlias = typing.Callable[
    [type[object]], tuple[typing.Any, ...]
]
#: The registry of an abstract class as a set of weak references, read by
#: ``abc._get_dump``, or ``None`` on an interpreter without it, where a
#: registration of a class whose metaclass has hooks is not found.
_abc_registry_of: _RegistryReader | None = vars(abc).get('_get_dump')
#: The abstract number classes whose registries are read. Reading the
#: registry of a class asks the class for an attribute, so only these are
#: opened, never an abstract class of the caller.
_NUMBER_CLASSES: tuple[type[object], ...] = (
    numbers.Number,
    numbers.Complex,
    numbers.Real,
    numbers.Rational,
    numbers.Integral,
)


def _registered(mro: tuple[type[object], ...], class_: type[object]) -> bool:
    """Tell whether a class of ``mro`` is registered with ``class_``.

    That is what ``issubclass`` finds for a class whose metaclass runs code
    of its own (review CVF-R12-02), without asking the class: the
    registries of ``class_`` and of the number classes below it are read
    as weak references, and what they hold is compared with the classes of
    ``mro`` by identity. Reading a registry asks the abstract class for an
    attribute, so an abstract class of the caller is never opened, and a
    class registered through one, or through ``fractions.Fraction``, is
    not found. Neither is a ``__subclasshook__`` called, which the number
    classes do not have.
    """
    if _abc_registry_of is None:
        return False

    abstract: type[object]
    for abstract in _NUMBER_CLASSES:
        if not any(base is class_ for base in _type_mro(abstract)):
            continue
        reference: typing.Any
        for reference in _abc_registry_of(abstract)[0]:
            entry: object = reference()
            if any(entry is base for base in mro):
                return True

    return False


#: The special methods of a metaclass that ``issubclass`` against an
#: abstract class can call: the hash and comparison of its weak set, and
#: the attribute lookup of the pure Python ``abc`` of PyPy.
_METACLASS_HOOKS: tuple[str, ...] = (
    '__hash__',
    '__eq__',
    '__getattribute__',
    '__getattr__',
)


def _plain_metaclass(kind: type[object]) -> bool:
    """Tell whether ``issubclass(kind, ...)`` runs only code of Python.

    That holds for ``type`` and ``abc.ABCMeta``, and for any metaclass
    whose classes other than these and ``object`` define none of
    ``_METACLASS_HOOKS`` in their namespaces and have only exact ``str``
    keys there.
    """
    meta: type[typing.Any] = typing.cast('type[typing.Any]', type(kind))
    if meta is type or meta is abc.ABCMeta:
        return True

    base: type[object]
    for base in _type_mro(meta):
        if base is type or base is abc.ABCMeta or base is object:
            continue

        # A key of a ``str`` subclass would run its ``__eq__`` in a lookup
        # (review CVF-FINAL-01). Such a key can stand for any of the hooks,
        # because Python fills the slots of a new class by lookups that
        # compare it, so it counts as one. Otherwise the hooks are looked
        # up, which finds a hook added later too. The cache of
        # ``_exact_keys`` is read here first, which saves a call.
        known: weakref.ref[type[object]] | None = _EXACT_KEYS.get(id(base))
        if (known is None or known() is not base) and not _exact_keys(base):
            return False
        namespace: typing.Mapping[str, object] = _type_namespace(base)
        name: str
        for name in _METACLASS_HOOKS:
            if name in namespace:
                return False

    return True


def _is_fraction(number: object) -> bool:
    """Tell whether a number is a ``fractions.Fraction``, of any load.

    The test is ``_messages.fraction_class_of``, the one that the labels
    of the error messages use as well (review CVF-R13-04).
    """
    return _fraction_class(type(number)) is not None


def _fraction_class(kind: type[object]) -> type[object] | None:
    """Return the ``fractions.Fraction`` of any load among the bases of kind.

    See ``_messages.fraction_class_of``.
    """
    return _messages.fraction_class_of(_type_mro(kind))


#: ``Fraction`` and the getters and setters of the slots ``_numerator`` and
#: ``_denominator``, in that order.
_FractionParts: typing.TypeAlias = tuple[
    type[typing.Any], typing.Any, typing.Any, typing.Any, typing.Any
]

#: The parts of ``Fraction``, filled by ``_fraction_slots`` when the first
#: Fraction is snapshotted. ``remap`` reads it to tell a plain Fraction by
#: its exact type without looking ``fractions`` up: while it is empty, or
#: holds a ``Fraction`` of an earlier load of the module, a Fraction misses
#: that test and goes the way of every other number. The one entry is a
#: tuple that is replaced as a whole, and a call reads it once and hands it
#: on, so another thread that replaces it cannot change the parts a call
#: works with (review CVF-R13-01).
_fraction_parts: list[_FractionParts] = []


def _fraction_slots(number: object) -> _FractionParts:
    """Return ``Fraction`` and the methods that read and write its parts.

    ``number`` is a Fraction. The parts are bound once, when the first
    Fraction is snapshotted, because the lookups cost more than the copy
    itself. A Fraction exists by then, so importing ``fractions`` here
    loads nothing new. When the ``Fraction`` that ``_fraction_class``
    finds for ``number`` is not the stored one, because ``fractions`` was
    loaded again since, the parts are bound again from the module. Two
    threads may both store them, with the same parts, and the stored entry
    is replaced as a whole. A Fraction of an earlier load gets the getters
    of its own class and the setters of the current one.
    """
    stored: _FractionParts | None = (
        _fraction_parts[0] if _fraction_parts else None
    )
    if stored is not None and type(number) is stored[0]:
        return stored

    own: type[object] = typing.cast(
        'type[object]', _fraction_class(type(number))
    )
    if stored is not None and own is stored[0]:
        return stored

    from fractions import Fraction

    slots: typing.Any = vars(Fraction)
    fresh: _FractionParts = (
        Fraction,
        slots['_numerator'].__get__,
        slots['_denominator'].__get__,
        slots['_numerator'].__set__,
        slots['_denominator'].__set__,
    )
    _fraction_parts[:] = [fresh]
    if own is Fraction:
        return fresh

    # A Fraction of another load of ``fractions`` is read with the slots of
    # its own class and copied into the current ``Fraction`` (review
    # CVF-R12-01).
    namespace: typing.Any = _type_namespace(own)
    return (
        Fraction,
        namespace['_numerator'].__get__,
        namespace['_denominator'].__get__,
        fresh[3],
        fresh[4],
    )


def _plain_int(number: int) -> int:
    """Return an int, copying an int subclass into a plain int."""
    return number if type(number) is int else int.__add__(number, 0)


def _fraction_snapshot(number: typing.Any) -> numbers.Rational:
    """Return a new plain ``fractions.Fraction`` with the value of a Fraction.

    This is ``_fraction_copy`` with the parts of ``_fraction_slots``.
    """
    return _fraction_copy(number, _fraction_slots(number))


def _fraction_copy(
    number: typing.Any, parts: _FractionParts
) -> numbers.Rational:
    """Return a new plain Fraction of ``parts`` with the value of ``number``.

    The two stored parts are read once, with the slot getters of ``parts``,
    so every later comparison and conversion works on the snapshot instead
    of calling the methods of the caller's object again (review CVF-R9-1).
    An exact Fraction is copied as well: its slots can be written, and a
    hook of an argument read later could change it (review CVF-R10-01).
    ``Fraction(number)`` would test ``number`` against ``numbers.Rational``
    with ``isinstance``, which raises for a class that cannot be hashed
    (review CVF-R9-4), so the copy is made from the slots.
    """
    fraction: type[typing.Any]
    get_numerator: typing.Any
    get_denominator: typing.Any
    set_numerator: typing.Any
    set_denominator: typing.Any
    (
        fraction,
        get_numerator,
        get_denominator,
        set_numerator,
        set_denominator,
    ) = parts
    numerator: typing.Any
    denominator: typing.Any
    try:
        numerator = get_numerator(number)
        denominator = get_denominator(number)
    except AttributeError:
        # A subclass whose ``__new__`` never stored the parts.
        return typing.cast(
            numbers.Rational, fraction(number.numerator, number.denominator)
        )

    # A plain int, the usual part, is kept without a call to ``_plain_int``.
    snapshot: typing.Any = object.__new__(fraction)
    set_numerator(
        snapshot,
        numerator if type(numerator) is int else _plain_int(numerator),
    )
    set_denominator(
        snapshot,
        denominator if type(denominator) is int else _plain_int(denominator),
    )
    return typing.cast(numbers.Rational, snapshot)


def _is_inexact_real(number: object) -> bool:
    """Tell whether a number sends ``remap`` to its float path.

    That is every real number that is not an integer: a ``float``, a
    ``fractions.Fraction`` and the float scalars of numpy, which are not all
    subclasses of ``float``.
    """
    return issubclass(type(number), float) or (
        _is_instance(number, numbers.Real)
        and not _is_instance(number, numbers.Integral)
    )


def _empty_range(kind: str, low: object, high: object) -> ValueError:
    """Return the error for an input or output range without a width."""
    return ValueError(
        f'{kind} range ({_messages.shown_number(low)} to '
        f'{_messages.shown_number(high)}) '
        'is empty'
    )


def _remap_int(
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> int:
    """Remap with int arithmetic and floor division."""
    number: int = int(value)
    low: int = int(old_min)
    high: int = int(old_max)
    out_high: int = int(new_max)
    out_low: int = int(new_min)

    old_range: int = high - low
    new_range: int = out_high - out_low

    if old_range == 0:
        raise _empty_range('Input', low, high)

    if new_range == 0:
        raise _empty_range('Output', out_low, out_high)

    # Floor division keeps the result integral.
    return (number - low) * new_range // old_range + out_low


def _exact_real(number: typing.Any) -> _ExactReal:
    """Normalise one argument of the float path of ``remap``.

    Nothing is rounded here, so the bounds can be compared exactly and an
    int beyond the float range stays usable.
    """
    if type(number) is float or type(number) is int:
        return number
    elif _is_instance(number, numbers.Integral):
        return operator.index(number)
    elif _is_fraction(number):
        return _fraction_snapshot(number)
    else:
        return float(number)


def _remap_exact(
    value: _ExactReal,
    old_min: _ExactReal,
    old_max: _ExactReal,
    new_min: _ExactReal,
    new_max: _ExactReal,
) -> float:
    """Remap finite numbers exactly and round the result once.

    A result beyond the float range is infinity with the sign of the result.
    """
    # Ordinary calculations do not need the fractions import.
    from fractions import Fraction

    low: Fraction = Fraction(old_min)
    out_low: Fraction = Fraction(new_min)
    exact: Fraction = (Fraction(value) - low) * (
        Fraction(new_max) - out_low
    ) / (Fraction(old_max) - low) + out_low
    try:
        return float(exact)
    except OverflowError:
        return math.inf if exact > 0 else -math.inf


def _remap_float_arithmetic(
    value: float,
    old_min: float,
    old_max: float,
    new_min: float,
    new_max: float,
) -> float | None:
    """Remap finite floats as 4.2.2 did, or return ``None``.

    ``None`` means that float arithmetic lost the result on the way: an
    intermediate value left the float range, or the product fell below the
    smallest normal float and lost its precision there.
    """
    offset: float = value - old_min
    old_range: float = old_max - old_min
    new_range: float = new_max - new_min
    if not (
        math.isfinite(offset)
        and math.isfinite(old_range)
        and math.isfinite(new_range)
    ):
        return None

    product: float = offset * new_range
    if not math.isfinite(product) or (
        offset != 0 and abs(product) < sys.float_info.min
    ):
        return None

    quotient: float = product / old_range
    result: float = quotient + new_min
    if not (math.isfinite(quotient) and math.isfinite(result)):
        return None

    return result


def _remap_nonfinite_value(
    value: float,
    old_min: _ExactReal,
    old_max: _ExactReal,
    new_min: _ExactReal,
    new_max: _ExactReal,
) -> float:
    """Remap a nan or infinite value with the arithmetic of 4.2.2.

    There is no exact result to save here, so every outcome of 4.2.2 stays,
    its errors for bounds that do not survive the conversion to float
    included.
    """
    low: float = float(old_min)
    old_range: float = float(old_max) - low
    out_low: float = float(new_min)
    new_range: float = float(new_max) - out_low

    if old_range == 0:
        raise _empty_range('Input', old_min, old_max)

    if new_range == 0:
        raise _empty_range('Output', new_min, new_max)

    return (value - low) * new_range / old_range + out_low


def _remap_float(
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> float:
    """Remap with float arithmetic, exactly where a float would be lost."""
    number: _ExactReal = _exact_real(value)
    low: _ExactReal = _exact_real(old_min)
    high: _ExactReal = _exact_real(old_max)
    # ``new_max`` is read before ``new_min``, as in 4.2.2, so that two
    # unusable arguments raise the error that they raised there.
    out_high: _ExactReal = _exact_real(new_max)
    out_low: _ExactReal = _exact_real(new_min)
    return _remap_reals(number, low, high, out_low, out_high)


def _check_bounds(
    low: _ExactReal,
    high: _ExactReal,
    out_low: _ExactReal,
    out_high: _ExactReal,
) -> None:
    """Raise ``ValueError`` for bounds that are no finite, non-empty ranges.

    The bounds are plain ints, floats or Fractions that no caller holds.
    """
    # Only a float can be infinite or nan, and the common call has none
    # among its bounds, so the loop is skipped for it.
    if (
        type(low) is float
        or type(high) is float
        or type(out_low) is float
        or type(out_high) is float
    ):
        name: str
        bound: _ExactReal
        for name, bound in zip(
            _REMAP_BOUNDS, (low, high, out_low, out_high), strict=True
        ):
            if isinstance(bound, float) and not math.isfinite(bound):
                raise ValueError(
                    f'{name} must be finite, got {_messages.shown(bound)}'
                )

    # The bounds are compared before anything is rounded: distinct ints that
    # share a float are a range, and '0' next to 0 is an empty one.
    if low == high:
        raise _empty_range('Input', low, high)

    if out_low == out_high:
        raise _empty_range('Output', out_low, out_high)


def _remap_reals(
    number: _ExactReal,
    low: _ExactReal,
    high: _ExactReal,
    out_low: _ExactReal,
    out_high: _ExactReal,
) -> float:
    """Remap the normalised arguments of the float path of ``remap``.

    Each argument is a plain int, a plain float or a plain Fraction that no
    caller holds, so nothing here runs the caller's code.
    """
    _check_bounds(low, high, out_low, out_high)

    if isinstance(number, float) and not math.isfinite(number):
        return _remap_nonfinite_value(number, low, high, out_low, out_high)

    result: float | None
    try:
        float_number: float = float(number)
        float_low: float = float(low)
        float_high: float = float(high)
        float_out_low: float = float(out_low)
        float_out_high: float = float(out_high)
    except OverflowError:
        # An int or Fraction beyond the float range.
        result = None
    else:
        if (
            float_low == float_high
            or float_out_low == float_out_high
            or (float_number == float_low and number != low)
        ):
            # The conversion to float collapsed a range or the offset, which
            # the exact numbers do not have at zero.
            result = None
        else:
            result = _remap_float_arithmetic(
                float_number,
                float_low,
                float_high,
                float_out_low,
                float_out_high,
            )

    if result is None:
        return _remap_exact(number, low, high, out_low, out_high)

    return result


def _remap_fraction_value(
    parts: _FractionParts,
    value: typing.Any,
    low: typing.Any,
    high: typing.Any,
    out_low: typing.Any,
    out_high: typing.Any,
) -> float:
    """Remap a plain Fraction between plain int and float bounds.

    This is ``_remap_reals`` for the common call with a Fraction, worked on
    the two ints of the Fraction instead of a copy: its float is
    ``numerator / denominator``, which ``float()`` of a Fraction computes
    as well. Only when the float arithmetic cannot give the result, or the
    float of the value equals the float of ``low``, is the Fraction built
    from the two ints and handed to ``_remap_reals``, which decides as for
    any other Fraction. ``parts`` are the parts of ``Fraction`` that the
    caller found ``value`` an instance of.
    """
    fraction: type[typing.Any]
    get_numerator: typing.Any
    get_denominator: typing.Any
    set_numerator: typing.Any
    set_denominator: typing.Any
    (
        fraction,
        get_numerator,
        get_denominator,
        set_numerator,
        set_denominator,
    ) = parts
    numerator: typing.Any
    denominator: typing.Any
    try:
        numerator = get_numerator(value)
        denominator = get_denominator(value)
    except AttributeError:
        # A Fraction whose parts were never stored.
        return _remap_reals(
            _fraction_copy(value, parts), low, high, out_low, out_high
        )

    # The parts are copied into plain ints, as ``_fraction_snapshot`` does.
    if type(numerator) is not int:
        numerator = _plain_int(numerator)
    if type(denominator) is not int:
        denominator = _plain_int(denominator)

    _check_bounds(low, high, out_low, out_high)

    result: float | None = None
    try:
        float_number: float = numerator / denominator
        float_low: float = float(low)
        float_high: float = float(high)
        float_out_low: float = float(out_low)
        float_out_high: float = float(out_high)
    except OverflowError:
        # A value or an int bound beyond the float range.
        pass
    else:
        if not (
            float_low == float_high
            or float_out_low == float_out_high
            or float_number == float_low
        ):
            result = _remap_float_arithmetic(
                float_number,
                float_low,
                float_high,
                float_out_low,
                float_out_high,
            )

    if result is None:
        snapshot: typing.Any = object.__new__(fraction)
        set_numerator(snapshot, numerator)
        set_denominator(snapshot, denominator)
        return _remap_reals(snapshot, low, high, out_low, out_high)

    return result


def _remap_plain_float(
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> float:
    """Remap plain ints and floats, at least one of them a float.

    This is the float path of ``_remap_float`` for the common case, without
    its checks: every argument becomes the float that equals it exactly,
    the ranges are not empty and the float arithmetic of 4.2.2 keeps its
    result. An infinite argument makes the offset or a range non-finite, so
    the arithmetic gives ``None`` for it. Anything else, nan included, goes
    to ``_remap_float``, which gives the same result for this case and the
    errors and exact results for the others.
    """
    try:
        number: float = float(value)
        low: float = float(old_min)
        high: float = float(old_max)
        out_low: float = float(new_min)
        out_high: float = float(new_max)
    except OverflowError:
        return _remap_float(value, old_min, old_max, new_min, new_max)

    if (
        number == value
        and low == old_min
        and high == old_max
        and out_low == new_min
        and out_high == new_max
        and low != high
        and out_low != out_high
    ):
        result: float | None = _remap_float_arithmetic(
            number, low, high, out_low, out_high
        )
        if result is not None:
            return result

    return _remap_float(value, old_min, old_max, new_min, new_max)


#: The types other than text that ``decimal.Decimal()`` converts: a tuple or
#: list holds the sign, digits and exponent.
_DECIMAL_SOURCES: tuple[type[object], ...] = (
    decimal.Decimal,
    int,
    float,
    tuple,
    list,
)


def _decimal_takes(argument: object) -> bool:
    """Tell whether ``decimal.Decimal()`` converts ``argument``, not text."""
    return issubclass(type(argument), _DECIMAL_SOURCES)


def _builtin_scalar(argument: typing.Any) -> typing.Any:
    """Copy an int, float or str subclass into the builtin type.

    The C ``decimal`` reads the value that an int or a float holds. The pure
    Python ``decimal`` of PyPy asks it for its ``__int__`` or ``__float__``,
    which a subclass can override, so the result would depend on the
    interpreter (review CVF-R9-6). ``int.__add__``, ``float.__mul__`` and
    ``str.__add__`` read the stored value on both, and keep the sign of
    ``-0.0``. Anything else is returned as it is.
    """
    if issubclass(type(argument), int):
        return int.__add__(argument, 0)
    elif issubclass(type(argument), float):
        return float.__mul__(argument, 1.0)
    elif issubclass(type(argument), str):
        return str.__add__(argument, '')
    else:
        return argument


#: ``tuple.__add__`` and ``list.__add__``, typed for the items they copy.
#: The class namespace gives them as plain functions, without the generic
#: signatures that the type checkers cannot fill in for an unbound method.
_tuple_add: typing.Callable[
    [tuple[object, ...], tuple[object, ...]], tuple[object, ...]
] = vars(tuple)['__add__']
_list_add: typing.Callable[[list[object], list[object]], list[object]] = vars(
    list
)['__add__']


def _plain_items(sequence: typing.Any) -> tuple[object, ...]:
    """Copy the items of a tuple or list, or a subclass, into a tuple.

    ``tuple.__add__`` and ``list.__add__`` read the stored items without
    calling the ``__len__``, ``__getitem__`` or ``__iter__`` of a subclass.
    """
    if issubclass(type(sequence), tuple):
        return _tuple_add(sequence, ())
    else:
        return tuple(_list_add(sequence, []))


#: Whether ``decimal`` is the pure Python module, as on PyPy, whose Decimal
#: keeps its parts in slots that can be read and written.
_PURE_DECIMAL: bool = '_int' in vars(decimal.Decimal)


def _decimal_snapshot(number: typing.Any) -> decimal.Decimal:
    """Return a new plain ``Decimal`` with the value of a Decimal.

    The C ``decimal`` copies the stored value. The pure Python ``decimal``
    of PyPy copies a Decimal by reading ``_exp``, ``_int``, ``_sign`` and
    ``_is_special`` through attribute lookup, which a property of the
    subclass answers (review CVF-R10-01). There the parts are read through
    the slots of ``Decimal`` instead, copied into builtin types, and set on
    a new plain Decimal. The slots can be written, so a part may be of any
    type: digits that are no text, or an exponent or sign that is no int
    or text, raise ``TypeError`` before any of their code runs (review
    CVF-R11-03).
    """
    if not _PURE_DECIMAL:
        return decimal.Decimal(number)

    namespace: typing.Any = vars(decimal.Decimal)
    try:
        exponent: object = namespace['_exp'].__get__(number)
        digits: object = namespace['_int'].__get__(number)
        sign: object = namespace['_sign'].__get__(number)
    except AttributeError:
        exponent = digits = sign = None

    if not (
        issubclass(type(digits), str)
        and issubclass(type(exponent), (int, str))
        and issubclass(type(sign), int)
    ):
        raise TypeError(
            f'{_messages.type_name(number)} holds parts that are no number'
        )

    copied: typing.Any = _builtin_scalar(exponent)
    snapshot: decimal.Decimal = object.__new__(decimal.Decimal)
    namespace['_exp'].__set__(snapshot, copied)
    namespace['_int'].__set__(snapshot, _builtin_scalar(digits))
    namespace['_sign'].__set__(snapshot, _builtin_scalar(sign))
    # Only the special values, infinity and the two nans, have a text
    # exponent, so the flag follows from the copied exponent.
    namespace['_is_special'].__set__(snapshot, issubclass(type(copied), str))
    return snapshot


def _sequence_scalar(item: typing.Any) -> typing.Any:
    """Copy one item of a Decimal sequence, or replace it by ``None``.

    An int, float or str is copied as ``_builtin_scalar`` does. Anything
    else is no valid sign, digit or exponent, and the pure Python
    ``decimal`` of PyPy would compare it with ``==`` or test it with
    ``isinstance``, which runs the code of the caller's object (review
    CVF-R10-04). The C ``decimal`` rejects ``None`` in its place with the
    same error.
    """
    if issubclass(type(item), (int, float, str)):
        return _builtin_scalar(item)
    else:
        return None


def _builtin_digits(digits: typing.Any) -> tuple[object, ...]:
    """Copy the digits of a ``(sign, digits, exponent)`` sequence.

    Digits that are no tuple or list become ``(None,)``, which the C
    ``decimal`` rejects with the error of the original and which the pure
    Python ``decimal`` rejects as well, instead of iterating the caller's
    object.
    """
    if issubclass(type(digits), (tuple, list)):
        return tuple(_sequence_scalar(item) for item in _plain_items(digits))
    else:
        return (None,)


def _builtin_copy(argument: typing.Any) -> typing.Any:
    """Copy an argument of the Decimal path into builtin types.

    A number is copied as ``_builtin_scalar`` does. ``Decimal()`` also takes
    a ``(sign, digits, exponent)`` tuple or list, which the pure Python
    ``decimal`` of PyPy reads through its ``__len__``, ``__getitem__`` and
    ``__iter__`` where the C ``decimal`` reads the stored items (review
    CVF-R9-7). Such a sequence becomes a plain tuple, its digits a plain
    tuple of copied items, and its sign and exponent copied items, the two
    levels that ``Decimal()`` reads. A list becomes a tuple, which
    ``Decimal()`` reads the same way. An item of no type that ``Decimal()``
    takes there is replaced as ``_sequence_scalar`` and ``_builtin_digits``
    describe, so the triple is checked without running caller code (review
    CVF-R10-04). The special exponents ``'F'``, ``'n'`` and ``'N'`` are
    text and stay as they are.
    """
    if not issubclass(type(argument), (tuple, list)):
        return _builtin_scalar(argument)

    parts: tuple[object, ...] = _plain_items(argument)
    if len(parts) != 3:
        # ``Decimal()`` rejects the size before it reads any item.
        return tuple(_sequence_scalar(part) for part in parts)

    sign: object
    digits: object
    exponent: object
    sign, digits, exponent = parts
    return (
        _sequence_scalar(sign),
        _builtin_digits(digits),
        _sequence_scalar(exponent),
    )


def _decimal_operand(name: str, argument: typing.Any) -> _DecimalOperand:
    """Convert one argument of the Decimal path of ``remap``."""
    # The common cases skip the checks below.
    if type(argument) is decimal.Decimal:
        # A C Decimal cannot be changed. The pure Python one of PyPy can,
        # through its slots, by the code of an argument read later, so it
        # is copied (review CVF-R11-04).
        return _decimal_snapshot(argument) if _PURE_DECIMAL else argument
    elif type(argument) is int or (
        type(argument) is float and math.isfinite(argument)
    ):
        return decimal.Decimal(argument)
    elif _is_fraction(argument):
        return _fraction_snapshot(argument)
    elif issubclass(type(argument), decimal.Decimal):
        return _decimal_snapshot(argument)

    # Every check below and ``Decimal()`` read the copy, so the hooks of an
    # int, float, str, tuple or list subclass are never called (review
    # CVF-R9-6 and CVF-R9-7).
    argument = _builtin_copy(argument)
    if (
        name != 'value'
        and issubclass(type(argument), float)
        and not math.isfinite(argument)
    ):
        # With ``FloatOperation`` trapped, ``Decimal(float)`` raises that
        # signal, which would hide the ``ValueError`` for a bound that is nan
        # or infinite. The explicit conversion never signals, and the caller's
        # context still sees the flag, as it does when it reads the float.
        decimal.getcontext().flags[decimal.FloatOperation] = True
        return decimal.Decimal.from_float(argument)

    if not issubclass(type(argument), str):
        # ``Decimal()`` takes these types and text. The pure Python
        # ``decimal`` of PyPy writes the ``repr`` of any other argument into
        # its error, which would run the caller's code, so the error is
        # raised here, in the words of the C ``decimal`` (review CVF-R9-5).
        if not _decimal_takes(argument):
            raise TypeError(
                f'conversion from {_messages.type_name(argument)} to '
                'Decimal is not supported'
            )

        return decimal.Decimal(argument)

    # Text that is no number signals ``InvalidOperation``. With that trap
    # switched off in the caller's context the text would become a quiet NaN,
    # so the text is read in a context that always raises. A context only
    # decides about the signal here, never about the digits that are kept.
    strict: decimal.Context = decimal.Context(traps=[decimal.InvalidOperation])
    # The pure Python ``decimal`` of PyPy writes the ``repr`` of the text into
    # its error, so a ``str`` subclass is read as the plain text it holds,
    # which has the same digits and a ``repr`` that cannot fail.
    # ``_builtin_copy`` above copied the characters with ``str.__add__``:
    # on PyPy ``str.__str__`` of a subclass asks its ``__len__`` (review
    # CVF-R9-6).
    text: str = argument
    try:
        return decimal.Decimal(text, strict)
    except decimal.InvalidOperation as exception:
        # The caller's context still sees the signal as a flag, as it does
        # when it reads the text itself.
        decimal.getcontext().flags[decimal.InvalidOperation] = True
        raise ValueError(
            f'{name} must be a number, got {_messages.shown(argument)}'
        ) from exception


def _in_context(
    context: decimal.Context, operand: _DecimalOperand
) -> decimal.Decimal:
    """Return an operand as a Decimal, dividing a Fraction in ``context``."""
    if isinstance(operand, decimal.Decimal):
        return operand

    return context.divide(
        decimal.Decimal(operator.index(operand.numerator)),
        decimal.Decimal(operator.index(operand.denominator)),
    )


def _same_bound(
    context: decimal.Context, low: _DecimalOperand, high: _DecimalOperand
) -> bool:
    """Tell whether two bounds are the same number in the arithmetic.

    Two Decimals compare exactly. A Fraction is compared as the Decimal it
    becomes at the precision of ``context``, which is the caller's, in a
    copy with the widest exponent range and no traps, whose flags are
    thrown away.
    """
    if isinstance(low, decimal.Decimal) and isinstance(high, decimal.Decimal):
        return low == high

    probe: decimal.Context = context.copy()
    probe.Emax = decimal.MAX_EMAX
    probe.Emin = decimal.MIN_EMIN
    probe.clear_traps()
    return _in_context(probe, low) == _in_context(probe, high)


#: The terms of the 4.2.2 arithmetic of ``remap`` before the quotient: the
#: product of the offset and the new range, the input range and ``new_min``.
_DecimalTerms: typing.TypeAlias = tuple[
    decimal.Decimal, decimal.Decimal, decimal.Decimal
]


def _remap_decimal_arithmetic(
    context: decimal.Context,
    value: _DecimalOperand,
    old_min: _DecimalOperand,
    old_max: _DecimalOperand,
    new_min: _DecimalOperand,
    new_max: _DecimalOperand,
) -> decimal.Decimal:
    """Remap with every operation rounded by ``context``, as 4.2.2 did."""
    product, old_range, out_low = _remap_decimal_terms(
        context, value, old_min, old_max, new_min, new_max
    )
    return context.add(context.divide(product, old_range), out_low)


def _remap_decimal_terms(
    context: decimal.Context,
    value: _DecimalOperand,
    old_min: _DecimalOperand,
    old_max: _DecimalOperand,
    new_min: _DecimalOperand,
    new_max: _DecimalOperand,
) -> _DecimalTerms:
    """Compute the terms before the quotient, rounded by ``context``.

    These are the operations of 4.2.2 up to the product: the conversion of
    a Fraction, both ranges, the offset and the product. The empty-range
    check comes after both subtractions, as in 4.2.2.
    """
    number: decimal.Decimal = _in_context(context, value)
    low: decimal.Decimal = _in_context(context, old_min)
    high: decimal.Decimal = _in_context(context, old_max)
    out_low: decimal.Decimal = _in_context(context, new_min)
    out_high: decimal.Decimal = _in_context(context, new_max)

    old_range: decimal.Decimal = context.subtract(high, low)
    new_range: decimal.Decimal = context.subtract(out_high, out_low)

    # Both subtractions come first, as in 4.2.2, so that their signals and
    # flags precede the empty range. A zero difference of two different
    # bounds underflowed, which the flags of ``context`` record, and is no
    # empty range.
    if old_range == 0 and _same_bound(context, old_min, old_max):
        raise _empty_range('Input', old_min, old_max)

    if new_range == 0 and _same_bound(context, new_min, new_max):
        raise _empty_range('Output', new_min, new_max)

    product: decimal.Decimal = context.multiply(
        context.subtract(number, low), new_range
    )
    return product, old_range, out_low


def _remap_decimal_nonfinite_value(
    context: decimal.Context,
    value: decimal.Decimal,
    old_min: _DecimalOperand,
    old_max: _DecimalOperand,
    new_min: _DecimalOperand,
    new_max: _DecimalOperand,
) -> decimal.Decimal:
    """Remap a NaN or infinite Decimal with the arithmetic of 4.2.2.

    There is no finite result to save here, so nothing is repeated in a
    wider exponent range. Every operation runs in ``context``, the context
    of the caller, which keeps every outcome of 4.2.2 with its signals and
    flags: bounds whose difference overflows signal ``decimal.Overflow``,
    and bounds whose difference rounds to zero are an empty range.
    """
    low: decimal.Decimal = _in_context(context, old_min)
    out_low: decimal.Decimal = _in_context(context, new_min)
    old_range: decimal.Decimal = context.subtract(
        _in_context(context, old_max), low
    )
    new_range: decimal.Decimal = context.subtract(
        _in_context(context, new_max), out_low
    )

    if old_range == 0:
        raise _empty_range('Input', old_min, old_max)

    if new_range == 0:
        raise _empty_range('Output', new_min, new_max)

    product: decimal.Decimal = context.multiply(
        context.subtract(value, low), new_range
    )
    return context.add(context.divide(product, old_range), out_low)


#: The exact recovery of ``remap`` may use at most this many digits per
#: digit of the caller's precision, plus ``_EXACT_SLACK``. The work grows
#: with the digits, so a bound that depends on the caller keeps a crafted
#: operand from forcing millions of digits. Longer computations take the
#: wide pass instead, which rounds every operation.
_EXACT_PER_DIGIT: int = 4
_EXACT_SLACK: int = 100

#: The signals that end the exact recovery: any rounding, or a number
#: beyond the widest exponent range. ``Subnormal`` is not one of them: a
#: term below the smallest normal exponent that is still exact needs no
#: rounding, and losing a digit there raises ``Rounded`` and ``Inexact``
#: as well (review CVF-R11-01).
_EXACT_TRAPS: tuple[type[decimal.DecimalException], ...] = (
    decimal.Clamped,
    decimal.DivisionByZero,
    decimal.FloatOperation,
    decimal.Inexact,
    decimal.InvalidOperation,
    decimal.Overflow,
    decimal.Rounded,
    decimal.Underflow,
)


#: The exact terms of the recovery of ``remap``: both ranges, the product of
#: the offset and the new range, and the numerator and the denominator of the
#: result.
_ExactTerms: typing.TypeAlias = tuple[
    decimal.Decimal,
    decimal.Decimal,
    decimal.Decimal,
    decimal.Decimal,
    decimal.Decimal,
]


def _exact_terms(
    exact: decimal.Context, numbers_: tuple[decimal.Decimal, ...]
) -> _ExactTerms | None:
    """Compute the terms of ``remap`` without rounding, if they fit.

    ``exact`` traps every signal, so ``None`` means that a term of the 4.2.2
    arithmetic needs more digits than it has or leaves the widest exponent
    range. The numerator of the result is no such term and may lie beyond
    that range (review CVF-R5-01).
    """
    value, low, high, out_low, out_high = numbers_
    try:
        old_range: decimal.Decimal = exact.subtract(high, low)
        new_range: decimal.Decimal = exact.subtract(out_high, out_low)
        product: decimal.Decimal = exact.multiply(
            exact.subtract(value, low), new_range
        )
        numerator, denominator = _exact_fraction(
            exact, product, out_low, old_range
        )
    except (decimal.DecimalException, ValueError):
        # ``ValueError``: the decimal module of PyPy keeps the digits as
        # text and converts them to an int, which the int string limit of
        # the interpreter refuses for a long number.
        return None

    return old_range, new_range, product, numerator, denominator


def _exact_fraction(
    exact: decimal.Context,
    product: decimal.Decimal,
    out_low: decimal.Decimal,
    old_range: decimal.Decimal,
) -> tuple[decimal.Decimal, decimal.Decimal]:
    """Return the numerator and the denominator of the result of ``remap``.

    The result is ``(product + new_min * old_range) / old_range``. The
    product ``new_min * old_range`` is no term of the 4.2.2 arithmetic, and
    it can leave the widest exponent range where the terms of the formula
    fit (review CVF-R5-01). So the numerator and the denominator are both
    divided by one power of ten, ``10**shift``, which centres their exponents
    on zero, and ``new_min`` and ``old_range`` share that power between them.
    The coefficients stay as they are, so every operation is still exact in
    ``exact``, and the quotient and its ideal exponent do not change.
    """
    # The numerator is at most one digit longer than its larger term.
    top: int = max(
        product.adjusted(), out_low.adjusted() + old_range.adjusted()
    )
    shift: int = (top + 1 + old_range.adjusted()) // 2
    low_shift: int = out_low.adjusted()
    numerator: decimal.Decimal = exact.add(
        exact.scaleb(product, -shift),
        exact.multiply(
            exact.scaleb(out_low, -low_shift),
            exact.scaleb(old_range, low_shift - shift),
        ),
    )
    return numerator, exact.scaleb(old_range, -shift)


def _decimal_exponent(number: decimal.Decimal) -> int:
    """Return the exponent of a finite Decimal without copying its digits.

    The pure Python ``decimal`` stores it in the slot ``_exp``, a plain int
    in a snapshot. Elsewhere the difference of the number with itself is an
    exact zero with the exponent of the number, which only its exponent and
    a single digit describe. The context has the widest exponent range and
    precision, so that zero is neither rounded nor clamped.
    """
    if _PURE_DECIMAL:
        exponent: int = vars(decimal.Decimal)['_exp'].__get__(number)
        return exponent

    probe: decimal.Context = decimal.Context(
        prec=decimal.MAX_PREC,
        Emax=decimal.MAX_EMAX,
        Emin=decimal.MIN_EMIN,
        traps=[],
    )
    return typing.cast(int, probe.subtract(number, number).as_tuple().exponent)


def _exact_digits(numbers_: tuple[decimal.Decimal, ...]) -> int:
    """Count the digits that the exact terms of ``remap`` can need at most.

    A difference or sum of the numbers has at most one digit more than the
    span from the highest leading digit to the lowest exponent among them,
    and a product at most the digits of both factors together.
    """
    top: int = max(number.adjusted() for number in numbers_)
    # The exponents are read without the digits, which ``as_tuple()`` would
    # copy into a tuple of their own before the budget is checked (review
    # CVF-R12-03).
    bottom: int = min(_decimal_exponent(number) for number in numbers_)
    span: int = top - bottom + 2
    return 2 * span + 1


def _remap_decimal_exact(
    caller: decimal.Context,
    wide: decimal.Context,
    operands: tuple[_DecimalOperand, ...],
) -> decimal.Decimal | None:
    """Remap exactly and round once in ``caller``, if the numbers allow it.

    The offset, both ranges, the product and the numerator
    ``product + new_min * old_range`` are computed without any rounding,
    the numerator scaled by a power of ten, and one division in the
    caller's context rounds the result, subnormal results included. Its
    ideal exponent is the one of the 4.2.2 arithmetic. Returns ``None``
    when the numbers could need more than ``_EXACT_PER_DIGIT`` digits per
    digit of the caller's precision plus ``_EXACT_SLACK``, when a term of
    the 4.2.2 arithmetic leaves the widest exponent range, and on PyPy also
    when one exceeds ``sys.get_int_max_str_digits()``.
    """
    # A Fraction is divided out at the precision of the caller first.
    convert: decimal.Context = wide.copy()
    convert.clear_flags()
    try:
        numbers_: tuple[decimal.Decimal, ...] = tuple(
            _in_context(convert, operand) for operand in operands
        )
    finally:
        _raise_flags(convert, caller)

    # The digits are counted before any work is done on them.
    digits: int = _exact_digits(numbers_)
    if digits > _EXACT_PER_DIGIT * caller.prec + _EXACT_SLACK:
        return None

    # The rounding of the caller decides the sign of an exact zero sum.
    exact: decimal.Context = decimal.Context(
        prec=digits,
        rounding=caller.rounding,
        Emax=decimal.MAX_EMAX,
        Emin=decimal.MIN_EMIN,
        traps=list(_EXACT_TRAPS),
    )
    terms: _ExactTerms | None = _exact_terms(exact, numbers_)
    if terms is None:
        return None

    old_range, new_range, product, numerator, denominator = terms
    # An exact difference is zero only for equal bounds.
    if old_range == 0:
        raise _empty_range('Input', operands[1], operands[2])

    if new_range == 0:
        raise _empty_range('Output', operands[3], operands[4])

    if not numerator.is_zero():
        return caller.divide(numerator, denominator)

    # A zero result: 4.2.2 adds ``new_min`` to the quotient, which decides
    # the sign and the exponent of the zero. The quotient is exact, either
    # zero or ``-new_min``, so the sum is the only operation that the caller
    # judges. Without traps an exponent beyond the range is only clamped.
    lenient: decimal.Context = exact.copy()
    lenient.clear_traps()
    return caller.add(lenient.divide(product, old_range), numbers_[3])


def _lost_to_the_exponent_range(
    trial: decimal.Context, underflow_counts: bool
) -> bool:
    """Tell whether the 4.2.2 arithmetic in ``trial`` needs the recovery.

    An ``Overflow`` anywhere does. An ``Underflow`` does only when
    ``underflow_counts``, which means that it was raised before the
    quotient. The quotient and the sum with ``new_min`` are rounded in the
    caller's context by 4.2.2 as well, so their result stays.
    """
    if trial.flags[decimal.Overflow]:
        return True

    return underflow_counts and bool(trial.flags[decimal.Underflow])


#: Every signal that has a flag in a ``decimal`` context. Iterating over
#: the flags of the C ``decimal`` is slow, and on CPython 3.15 the flags of
#: a new context refuse it.
_DECIMAL_SIGNALS: tuple[type[decimal.DecimalException], ...] = (
    decimal.Clamped,
    decimal.DivisionByZero,
    decimal.Inexact,
    decimal.Rounded,
    decimal.Subnormal,
    decimal.Overflow,
    decimal.Underflow,
    decimal.InvalidOperation,
    decimal.FloatOperation,
)


def _raise_flags(source: decimal.Context, target: decimal.Context) -> None:
    """Set every flag that is raised in ``source`` on ``target`` as well."""
    signal: type[decimal.DecimalException]
    for signal in _DECIMAL_SIGNALS:
        if source.flags[signal]:
            target.flags[signal] = True


def _judged_by(
    caller: decimal.Context, result: decimal.Decimal
) -> decimal.Decimal:
    """Bring a result of the wide pass into the caller's context.

    Unary plus rounds and clamps the result there, with the caller's traps
    and flags, but it also clears the sign of ``-0`` in every rounding but
    ``ROUND_FLOOR``. A zero added to itself keeps its sign in every rounding
    and is clamped like the plus would clamp it.
    """
    if result.is_zero():
        return caller.add(result, result)

    return caller.plus(result)


def _remap_decimal(
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> decimal.Decimal:
    """Remap with Decimal arithmetic at the precision of the caller."""
    number: _DecimalOperand = _decimal_operand('value', value)
    low: _DecimalOperand = _decimal_operand('old_min', old_min)
    high: _DecimalOperand = _decimal_operand('old_max', old_max)
    # ``new_max`` is read before ``new_min``, as in 4.2.2, so that two
    # unusable arguments raise the error that they raised there, with the
    # flags that reading the first one sets.
    out_high: _DecimalOperand = _decimal_operand('new_max', new_max)
    out_low: _DecimalOperand = _decimal_operand('new_min', new_min)

    # Finiteness comes before any comparison, because comparing a signalling
    # NaN raises ``decimal.InvalidOperation``.
    name: str
    bound: _DecimalOperand
    for name, bound in zip(
        _REMAP_BOUNDS, (low, high, out_low, out_high), strict=True
    ):
        if isinstance(bound, decimal.Decimal) and not bound.is_finite():
            raise ValueError(
                f'{name} must be finite, got {_messages.shown(bound)}'
            )

    caller: decimal.Context = decimal.getcontext()
    if isinstance(number, decimal.Decimal) and not number.is_finite():
        return _remap_decimal_nonfinite_value(
            caller, number, low, high, out_low, out_high
        )

    # The arithmetic of 4.2.2 runs first, in a copy of the caller's context,
    # so that the flags of a discarded attempt never reach the caller.
    trial: decimal.Context = caller.copy()
    trial.clear_flags()
    # An exception before the quotient leaves this set, so an underflow
    # there counts.
    early_underflow: bool = True
    result: decimal.Decimal
    try:
        product, old_range, minimum = _remap_decimal_terms(
            trial, number, low, high, out_low, out_high
        )
        early_underflow = bool(trial.flags[decimal.Underflow])
        result = trial.add(trial.divide(product, old_range), minimum)
    except ValueError:
        # Equal bounds are an empty range in any exponent range, so this is
        # the outcome of 4.2.2, with the flags of both subtractions.
        _raise_flags(trial, caller)
        raise
    except decimal.DecimalException:
        # With ``Overflow`` untrapped an infinite intermediate can end in
        # ``InvalidOperation``, so the flags decide and not the exception.
        if not _lost_to_the_exponent_range(trial, early_underflow):
            _raise_flags(trial, caller)
            raise
    else:
        if not _lost_to_the_exponent_range(trial, early_underflow):
            # Nothing overflowed and nothing underflowed before the
            # quotient: this is the result of 4.2.2, with its flags.
            _raise_flags(trial, caller)
            return result

    # An intermediate overflowed, or one before the quotient underflowed.
    # The widest exponent range at the precision of the caller holds the
    # numbers that the caller's own range cannot hold on the way. The
    # caller's context is unchanged since the trial, so it is copied here.
    wide: decimal.Context = caller.copy()
    wide.clear_flags()
    wide.Emax = decimal.MAX_EMAX
    wide.Emin = decimal.MIN_EMIN

    # Compute the exact result and round it once in the caller's context.
    exact: decimal.Decimal | None = _remap_decimal_exact(
        caller, wide, (number, low, high, out_low, out_high)
    )
    if exact is not None:
        return exact

    # The exact numbers are too long, or a term of the 4.2.2 arithmetic
    # leaves the widest exponent range.
    # Repeat the arithmetic in the wide context, and let the caller's
    # context judge the final value alone.
    try:
        result = _remap_decimal_arithmetic(
            wide, number, low, high, out_low, out_high
        )
    finally:
        _raise_flags(wide, caller)

    return _judged_by(caller, result)


@typing.overload
def remap(
    value: decimal.Decimal,
    old_min: decimal.Decimal | float,
    old_max: decimal.Decimal | float,
    new_min: decimal.Decimal | float,
    new_max: decimal.Decimal | float,
) -> decimal.Decimal:
    """Overload: a ``Decimal`` ``value`` yields a ``Decimal`` result."""


@typing.overload
def remap(
    value: decimal.Decimal | float,
    old_min: decimal.Decimal,
    old_max: decimal.Decimal | float,
    new_min: decimal.Decimal | float,
    new_max: decimal.Decimal | float,
) -> decimal.Decimal:
    """Overload: a ``Decimal`` ``old_min`` yields a ``Decimal`` result."""


@typing.overload
def remap(
    value: decimal.Decimal | float,
    old_min: decimal.Decimal | float,
    old_max: decimal.Decimal,
    new_min: decimal.Decimal | float,
    new_max: decimal.Decimal | float,
) -> decimal.Decimal:
    """Overload: a ``Decimal`` ``old_max`` yields a ``Decimal`` result."""


@typing.overload
def remap(
    value: decimal.Decimal | float,
    old_min: decimal.Decimal | float,
    old_max: decimal.Decimal | float,
    new_min: decimal.Decimal,
    new_max: decimal.Decimal | float,
) -> decimal.Decimal:
    """Overload: a ``Decimal`` ``new_min`` yields a ``Decimal`` result."""


@typing.overload
def remap(
    value: decimal.Decimal | float,
    old_min: decimal.Decimal | float,
    old_max: decimal.Decimal | float,
    new_min: decimal.Decimal | float,
    new_max: decimal.Decimal,
) -> decimal.Decimal:
    """Overload: a ``Decimal`` ``new_max`` yields a ``Decimal`` result."""


# Note that float captures both int and float types so we don't need to
# specify them separately
@typing.overload
def remap(
    value: float,
    old_min: float,
    old_max: float,
    new_min: float,
    new_max: float,
) -> float:
    """Overload: all-``float`` (or ``int``) inputs yield a ``float``."""


def remap(  # pyright: ignore[reportInconsistentOverload]
    value: _TN,
    old_min: _TN,
    old_max: _TN,
    new_min: _TN,
    new_max: _TN,
) -> _TN:
    """
    Remap a value from one range into another.

    >>> remap(500, 0, 1000, 0, 100)
    50
    >>> remap(250.0, 0.0, 1000.0, 0.0, 100.0)
    25.0
    >>> remap(-75, -100, 0, -1000, 0)
    -750
    >>> remap(33, 0, 100, -500, 500)
    -170
    >>> remap(decimal.Decimal('250.0'), 0.0, 1000.0, 0.0, 100.0)
    Decimal('25.0')

    This is a great use case example. Take an AVR that has dB values the
    minimum being -80dB and the maximum being 10dB and you want to convert
    volume percent to the equivalent in that dB range

    >>> remap(46.0, 0.0, 100.0, -80.0, 10.0)
    -38.6

    Avoid losing a representable float result to an intermediate product
    that overflows, rounds to zero or falls below the smallest normal float,
    where it keeps only a few of its bits:

    >>> remap(1e200, 0.0, 1e200, 0.0, 1e200)
    1e+200
    >>> remap(1e-200, 0.0, 1e-200, 0.0, 1e-200)
    1e-200
    >>> remap(1e-160, 0.0, 1e-160, 0.0, 1e-160)
    1e-160

    An ``int`` that is too large for a ``float``, and bounds that only differ
    beyond the precision of a ``float``, are calculated exactly instead of
    being converted first:

    >>> remap(10**400, 0.0, 10**400, 0, 100)
    100.0
    >>> remap(2**53 + 1, 2**53, 2**53 + 1, 0.0, 1.0)
    1.0

    The same goes for a range that is wider than the largest ``float``:

    >>> remap(0.0, -1e308, 1e308, 0.0, 1.0)
    0.5

    Such a result is calculated exactly and rounded once, so it is also kept
    when only the sum with ``new_min`` brings it back into the float range:

    >>> remap(1.5, 0.0, 1.0, -1.7e308, 0.0)
    8.5e+307

    I added using decimal.Decimal so floating point math errors can be avoided.
    Here is an example of a floating point math error
    >>> 0.1 + 0.1 + 0.1
    0.30000000000000004

    If floating point remaps need to be done my suggestion is to pass at least
    one parameter as a `decimal.Decimal`. This will ensure that the output
    from this function is accurate, as long as every value with a fraction is
    a `decimal.Decimal` itself. A `float` is converted exactly, with its
    binary rounding error included:

    >>> remap(0.1, 0, 1, 0, decimal.Decimal(10))
    Decimal('1.000000000000000055511151231')
    >>> remap(decimal.Decimal('0.1'), 0, 1, 0, 10)
    Decimal('1.0')

    On the Decimal path a subclass of `int`, `float`, `str`, `tuple` or
    `list` is read by the value it holds, on PyPy as on CPython, so its own
    conversion and sequence methods are not called.

    Every step of the Decimal arithmetic is rounded to the precision of the
    current decimal context, 28 digits unless it was changed. A value with
    more digits than that loses the rest, even when it maps to itself:

    >>> long = decimal.Decimal('12345678901234567890123456789012345.5')
    >>> remap(long, 0, 1, 0, 1)
    Decimal('1.234567890123456789012345679E+34')

    An intermediate value may leave the exponent range of the context, as
    long as the result fits in it:

    >>> large = decimal.Decimal('1E+500000')
    >>> remap(large, 0, large, 0, large) == large
    True

    That recovery runs when an operation overflows, or when one before the
    quotient underflows: the conversion of a Fraction, a range, the offset
    or the product. A quotient or a sum with ``new_min`` that underflows is
    rounded in the context, as in 4.2.2, so such a call keeps its 4.2.2
    result, flags and exceptions.

    When the exact computation needs at most four digits per digit of the
    context's precision plus 100, and on PyPy no more than
    ``sys.get_int_max_str_digits()`` because its ``decimal`` module converts
    the digits to an int, such a call is computed exactly and the exact
    result is rounded once in the context, which decides about it as it does
    for any other operation, with its own traps and flags. The bound keeps a
    crafted operand from forcing a computation with millions of digits.
    Numbers whose exponents lie further apart, such as the ones above, are
    repeated with the widest exponent range at the precision of the context
    instead, rounding every operation, so a subnormal result can be rounded
    twice there. A zero keeps the sign that the 4.2.2 arithmetic gives it on
    both routes.

    That works while every intermediate value of the 4.2.2 arithmetic fits
    the widest exponent range that ``decimal`` has, ``decimal.MAX_EMAX`` and
    ``decimal.MIN_EMIN``. An intermediate value beyond it signals
    ``decimal.Overflow`` or ``decimal.Underflow`` in the current context,
    even when the result itself would fit. With the default traps the first
    is an exception and the second gives a zero and sets its flag. The exact
    computation also multiplies ``new_min`` by the input range, which 4.2.2
    does not. It scales that product by a power of ten, so it has no such
    limit.

    Text that is no number, such as ``'abc'``, raises ``ValueError`` on
    every path. On the Decimal path that does not depend on the traps of the
    current decimal context. An argument of a type that is no number and no
    text, such as ``None``, raises ``TypeError``, as in 4.2.2. On the
    Decimal path a ``(sign, digits, exponent)`` tuple or list that
    ``Decimal`` accepts counts as a number, as in 4.2.2, and any other
    tuple or list raises ``ValueError``.

    A real number that is not an integer selects float arithmetic, whatever
    its type, so a ``fractions.Fraction`` is not cut to an ``int``. A
    subclass of ``Fraction`` is read once, as the plain Fraction of its
    ``numerator`` and ``denominator``. Next to a ``Decimal`` a Fraction is
    divided out at the precision of the context:

    >>> import fractions
    >>> remap(fractions.Fraction(1, 2), 0, 1, 0, 100)
    50.0
    >>> remap(fractions.Fraction(1, 2), 0, 1, 0, decimal.Decimal(100))
    Decimal('50.0')

    I left passing `floats` for backwards compatibility and there is no
    conversion done from float to `decimal.Decimal` unless one of the passed
    parameters has a type of `decimal.Decimal`. This will ensure that any
    existing code that uses this function will work exactly how it has in the
    past.

    Some edge cases to test
    >>> remap(1, 0, 0, 1, 2)
    Traceback (most recent call last):
    ...
    ValueError: Input range (0 to 0) is empty

    >>> remap(1, 1, 2, 0, 0)
    Traceback (most recent call last):
    ...
    ValueError: Output range (0 to 0) is empty

    Every bound has to be finite, as a ``float`` and as a ``Decimal``:

    >>> remap(0.5, float('inf'), float('inf'), 0.0, 1.0)
    Traceback (most recent call last):
    ...
    ValueError: old_min must be finite, got inf

    On the Decimal path that does not depend on the traps of the current
    decimal context either: a float bound that is nan or infinite raises
    this ``ValueError`` also with ``decimal.FloatOperation`` trapped, where a
    finite float signals as it did in 4.2.2.

    A ``value`` that is nan or infinite is not an error. It gives the nan or
    infinity that the arithmetic makes of it. Nothing is calculated exactly
    or repeated in a wider exponent range for such a value, so bounds whose
    difference does not fit a ``float``, or the exponent range of the decimal
    context, fail or signal as that subtraction does.

    Args:
        value (int, float, decimal.Decimal): Value to be converted.
        old_min (int, float, decimal.Decimal): Minimum of the range for the
            value that has been passed.
        old_max (int, float, decimal.Decimal): Maximum of the range for the
            value that has been passed.
        new_min (int, float, decimal.Decimal): The minimum of the new range.
        new_max (int, float, decimal.Decimal): The maximum of the new range.

    Returns: int, float, decimal.Decimal: Value that has been re-ranged. If
        any of the parameters passed is a `decimal.Decimal`, all of the
        parameters will be converted to `decimal.Decimal`. The same thing also
        happens if one of the parameters is a `float`, or another real number
        that is not an integer, such as a `fractions.Fraction` or a numpy
        float scalar. Otherwise, all
        parameters will get converted into an `int`. Technically, you can pass
        a `str` of an integer and it will get converted. The returned value
        type will be `decimal.Decimal` if any of the passed parameters are
        `decimal.Decimal`, the return type will be `float` if any of the
        passed parameters are a `float` or another real number that is not
        an integer, otherwise the returned type will be `int`.
    """
    # Plain ints and floats, the common case, are told apart by their exact
    # types alone, which is much cheaper than the checks of
    # ``_remap_checked``. The types are compared by identity, because
    # hashing a type, as a set lookup would, runs the code of its metaclass
    # (review CVF-R9-3).
    value_kind: type[object] = type(value)
    old_min_kind: type[object] = type(old_min)
    old_max_kind: type[object] = type(old_max)
    new_min_kind: type[object] = type(new_min)
    new_max_kind: type[object] = type(new_max)
    result: _aliases.DecimalNumber
    if (
        value_kind is int
        and old_min_kind is int
        and old_max_kind is int
        and new_min_kind is int
        and new_max_kind is int
    ):
        result = _remap_int(value, old_min, old_max, new_min, new_max)
    elif (
        (value_kind is float or value_kind is int)
        and (old_min_kind is float or old_min_kind is int)
        and (old_max_kind is float or old_max_kind is int)
        and (new_min_kind is float or new_min_kind is int)
        and (new_max_kind is float or new_max_kind is int)
    ):
        # Not all of them are ints, so at least one is a float.
        result = _remap_plain_float(value, old_min, old_max, new_min, new_max)
    else:
        # A plain Fraction among plain ints and floats skips the checks of
        # ``_remap_checked`` as well, but is copied like any other Fraction.
        # Its type is known once a Fraction has been copied, and until then
        # it goes the way of every other number. The parts are read once and
        # handed on (review CVF-R13-01).
        parts: _FractionParts | None = (
            _fraction_parts[0] if _fraction_parts else None
        )
        fraction: type[object] | None = None if parts is None else parts[0]
        if parts is not None and (
            (
                value_kind is fraction
                or value_kind is int
                or value_kind is float
            )
            and (
                old_min_kind is fraction
                or old_min_kind is int
                or old_min_kind is float
            )
            and (
                old_max_kind is fraction
                or old_max_kind is int
                or old_max_kind is float
            )
            and (
                new_min_kind is fraction
                or new_min_kind is int
                or new_min_kind is float
            )
            and (
                new_max_kind is fraction
                or new_max_kind is int
                or new_max_kind is float
            )
        ):
            if (
                value_kind is fraction
                and old_min_kind is not fraction
                and old_max_kind is not fraction
                and new_min_kind is not fraction
                and new_max_kind is not fraction
            ):
                result = _remap_fraction_value(
                    parts, value, old_min, old_max, new_min, new_max
                )
            else:
                result = _remap_fractions(
                    parts, value, old_min, old_max, new_min, new_max
                )
        else:
            result = _remap_checked(value, old_min, old_max, new_min, new_max)

    return typing.cast(_TN, result)


def _remap_fractions(
    parts: _FractionParts,
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> float:
    """Remap plain ints, floats and Fractions, with a Fraction among them.

    Every Fraction is copied with ``parts``, the parts of the ``Fraction``
    that the caller found them instances of, so ``_remap_reals`` works on
    numbers that no caller holds.
    """
    fraction: type[typing.Any] = parts[0]
    # Only a Fraction is copied, and ``new_max`` is read before ``new_min``,
    # as in ``_remap_float``.
    number: typing.Any = (
        _fraction_copy(value, parts) if type(value) is fraction else value
    )
    low: typing.Any = (
        _fraction_copy(old_min, parts)
        if type(old_min) is fraction
        else old_min
    )
    high: typing.Any = (
        _fraction_copy(old_max, parts)
        if type(old_max) is fraction
        else old_max
    )
    out_high: typing.Any = (
        _fraction_copy(new_max, parts)
        if type(new_max) is fraction
        else new_max
    )
    out_low: typing.Any = (
        _fraction_copy(new_min, parts)
        if type(new_min) is fraction
        else new_min
    )
    return _remap_reals(number, low, high, out_low, out_high)


def _remap_checked(
    value: typing.Any,
    old_min: typing.Any,
    old_max: typing.Any,
    new_min: typing.Any,
    new_max: typing.Any,
) -> _aliases.DecimalNumber:
    """Remap arguments that are not all plain ints and floats.

    One common type for the arithmetic: Decimal if any argument is a
    Decimal, otherwise float if any is a real number that is not an integer,
    otherwise int. This preserves the caller's precision instead of silently
    downcasting.
    """
    arguments: tuple[typing.Any, ...] = (
        value,
        old_min,
        old_max,
        new_min,
        new_max,
    )
    if any(
        issubclass(type(argument), decimal.Decimal) for argument in arguments
    ):
        return _remap_decimal(value, old_min, old_max, new_min, new_max)
    elif any(_is_inexact_real(argument) for argument in arguments):
        return _remap_float(value, old_min, old_max, new_min, new_max)
    else:
        return _remap_int(value, old_min, old_max, new_min, new_max)
