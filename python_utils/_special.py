"""Helpers for special values in arguments, shared by the checks for them.

An error message shows the value that was refused. The modules that check
their arguments build that part of the message here, so that a value which
cannot be shown never replaces the error it belongs to. They also ask here
whether a value is nan, because a ``Decimal`` nan cannot be compared.
"""

import decimal
import math
import operator
import sys
import types
import typing

#: The most levels of containers that a message shows, the outer one
#: included. A container below that is shown as its brackets around ``...``.
_MAX_DEPTH: int = 2

#: The most items of one container that a message shows, then ``...``.
_MAX_ITEMS: int = 8

#: The most characters that a message shows of a container, in total.
_MAX_LENGTH: int = 200

#: The text of a container that is not shown again, by its type.
_SHOWN_BEFORE: dict[type, str] = {list: '[...]', tuple: '(...)', dict: '{...}'}

#: The descriptor of ``type`` itself for the qualified name of a class. A
#: metaclass cannot change what it reads.
_read_qualname: typing.Any = type.__dict__['__qualname__'].__get__

#: The ``repr`` of ``type`` itself, which a metaclass cannot change.
_type_repr: typing.Any = type.__repr__


def _is(value: typing.Any, cls: typing.Any) -> bool:
    """Tell whether a value is of a class, by its type alone.

    ``isinstance`` asks the value for its ``__class__`` when its type is no
    subclass, which runs a ``__getattribute__`` of its own.
    """
    return issubclass(type(value), cls)


_T = typing.TypeVar('_T')


def is_a(
    value: object, cls: type[_T] | tuple[type[_T], ...]
) -> typing.TypeGuard[_T]:
    """Tell whether a value is an instance of a class, by its type alone.

    ``isinstance`` asks a value for its ``__class__`` when its type is no
    subclass of ``cls``, and believes the answer, so a ``__class__``
    property of the caller runs in the check and can pass a value off as
    another type. Here the type is asked nothing.

    >>> is_a(True, int), is_a(1, (str, bytes))
    (True, False)
    """
    return issubclass(type(value), cls)


def copy_text(text: str) -> str:
    """Return a plain copy of a ``str``, of a subclass too, by ``str`` itself.

    A class name can be a ``str`` subclass. Formatting it runs its
    ``__format__``, ``str()`` its ``__str__``, and the ``str.__str__`` of
    PyPy its ``__len__``. Slicing with the method of ``str`` runs none.
    """
    return str.__getitem__(text, slice(None))


def type_label(value: typing.Any) -> str:
    """Return the label of a value that is shown by its type alone.

    The qualified name of the class is read through the descriptor of
    ``type`` itself, so no ``__qualname__`` of a metaclass and no hook of
    the value runs.

    >>> type_label(object())
    '<object object>'
    """
    try:
        return f'<{copy_text(_read_qualname(type(value)))} object>'
    except Exception:
        return '<object>'


def describe_class(value: object) -> str:
    """Return the text of the class of a value, ``<class 'int'>``.

    >>> describe_class(2)
    "<class 'int'>"
    """
    return describe_type(type(value))


def describe_type(cls: type) -> str:
    """Return the text of a class for an error message, ``<class 'int'>``.

    That is the ``repr`` of ``type`` itself, which a metaclass with a
    ``__repr__`` of its own does not change.

    >>> describe_type(int)
    "<class 'int'>"
    """
    try:
        return typing.cast(str, _type_repr(cls))
    except Exception:
        return type_label(cls)


def _native(descriptor: object) -> bool:
    """Tell whether a descriptor of a built-in class is implemented in C.

    Such a descriptor reads the stored value without any lookup on the
    instance. The pure Python ``datetime`` and ``decimal`` of PyPy define
    properties and functions instead, which read attributes of the instance
    and so pass through the hooks of a subclass.
    """
    return type(descriptor).__name__ in (
        'getset_descriptor',
        'member_descriptor',
        'wrapper_descriptor',
        'method_descriptor',
    )


def _int_text(value: int) -> str:
    """Return an int as ``int.__repr__`` writes it, or its size if it cannot.

    CPython refuses to write an int of more digits than
    ``sys.get_int_max_str_digits()`` allows.
    """
    try:
        return int.__repr__(value)
    except ValueError:
        return f'<int of {int.bit_length(value)} bits>'


def _builtin_text(value: typing.Any) -> str | None:
    """Return the text of a value of a built-in scalar type, by its method.

    The method of the built-in type reads the stored value and runs no
    hook of a subclass. None for a value of any other type.
    """
    if value is None:
        return 'None'
    method: typing.Any
    for cls, method in _BUILTIN_REPRS:
        if _is(value, cls):
            return typing.cast(str, method(value))
    if _is(value, decimal.Decimal):
        if not _native(decimal.Decimal.__str__):
            return _pure_decimal_text(value)
        return f"Decimal('{decimal.Decimal.__str__(value)}')"
    parts: tuple[typing.Any, typing.Any] | None = fraction_parts(value)
    if parts is not None:
        return _fraction_text(value, parts)
    return None


#: The names of a special pure Python ``Decimal`` by its stored exponent.
_SPECIAL_DECIMALS: dict[str, str] = {'F': 'Infinity', 'n': 'NaN', 'N': 'sNaN'}

#: The bound of the exponents a label writes: at most six decimal digits.
_EXPONENT_BOUND: int = 10**6


def _decimal_fields(value: typing.Any) -> tuple[typing.Any, ...] | None:
    """Return the sign, digits, exponent and special flag of a ``Decimal``.

    They are read through the slot descriptors of the pure Python
    ``Decimal``, and returned only when each is of the exact built-in type
    that class stores: an int sign of 0 or 1, a str of ASCII digits, an
    int exponent or the str of a special value, and a bool. None for any
    other field, or one that is not set.
    """
    try:
        sign: typing.Any = _field(decimal.Decimal, '_sign', value)
        digits: typing.Any = _field(decimal.Decimal, '_int', value)
        exponent: typing.Any = _field(decimal.Decimal, '_exp', value)
        special: typing.Any = _field(decimal.Decimal, '_is_special', value)
    except AttributeError:
        return None
    if type(sign) is not int or not 0 <= sign <= 1:
        return None
    if type(digits) is not str or not (
        str.isascii(digits) and (digits == '' or str.isdigit(digits))
    ):
        return None
    if type(special) is not bool:
        return None
    if special:
        if type(exponent) is not str or exponent not in _SPECIAL_DECIMALS:
            return None
    elif type(exponent) is not int or digits == '':
        return None
    return sign, digits, exponent, special


def _pure_decimal_text(value: typing.Any) -> str | None:
    """Write a pure Python ``Decimal`` from its four stored fields.

    The pure Python ``Decimal`` of PyPy writes itself through attributes of
    the instance and the current context, so neither is asked: the text is
    built here as ``Decimal.__str__`` builds it in the default context. A
    value with odd fields, more digits than an int may have as text, or an
    exponent of more than six digits gives None, and is shown by its type.
    """
    fields: tuple[typing.Any, ...] | None = _decimal_fields(value)
    if fields is None:
        return None
    sign: str = '-' if fields[0] else ''
    digits: str = fields[1]
    # The budget holds for the payload of a nan as for a coefficient, and
    # it is checked before anything is written (TIME-FINAL-06).
    if not _within_int_digits(digits):
        return None
    if fields[3]:
        payload: str = '' if fields[2] == 'F' else digits
        return f"Decimal('{sign}{_SPECIAL_DECIMALS[fields[2]]}{payload}')"
    exponent: int = fields[2]
    # The exponent is compared, not written: an int past the int string
    # limit cannot be written as text.
    if not -_EXPONENT_BOUND < exponent < _EXPONENT_BOUND:
        return None
    return f"Decimal('{sign}{_decimal_digits_text(digits, exponent)}')"


def _within_int_digits(digits: str) -> bool:
    """Tell whether text of digits is within the int string limit, if any.

    CPython 3.10.6 and older have no ``sys.get_int_max_str_digits`` and no
    limit, as a limit of zero means (TIME-G11-06).
    """
    limit: typing.Any = getattr(sys, 'get_int_max_str_digits', None)
    return limit is None or not limit() or str.__len__(digits) <= limit()


def _decimal_digits_text(digits: str, exponent: int) -> str:
    """Place the point and the exponent as ``Decimal.__str__`` does."""
    left: int = exponent + str.__len__(digits)
    point: int = left if exponent <= 0 and left > -6 else 1
    text: str
    if point <= 0:
        text = '0.' + '0' * -point + digits
    elif point >= str.__len__(digits):
        text = digits + '0' * (point - str.__len__(digits))
    else:
        text = f'{digits[:point]}.{digits[point:]}'
    if left == point:
        return text
    return f'{text}E{left - point:+d}'


def _fraction_text(
    value: typing.Any, parts: tuple[typing.Any, typing.Any]
) -> str:
    """Return a ``Fraction`` from the numerator and denominator it stores.

    A part with more digits than ``sys.get_int_max_str_digits()`` allows
    gives the wording 4.2.2 gave such a value, with the name of its type.
    """
    try:
        numerator: str = int.__repr__(parts[0])
        denominator: str = int.__repr__(parts[1])
    except ValueError:
        return f'<{_type_name(value)} with too many digits to show>'
    return f'Fraction({numerator}, {denominator})'


#: The name of a class, read past a metaclass.
_read_name: typing.Any = type.__dict__['__name__'].__get__


def _type_name(value: object) -> str:
    """Return the name of the type of a value, read past a metaclass."""
    return copy_text(_read_name(type(value)))


#: The built-in scalar types and the method that writes each, ``bool``
#: before ``int``.
_BUILTIN_REPRS: tuple[tuple[type, typing.Any], ...] = (
    (bool, bool.__repr__),
    (int, _int_text),
    (float, float.__repr__),
    (complex, complex.__repr__),
    (str, str.__repr__),
    (bytes, bytes.__repr__),
    (bytearray, bytearray.__repr__),
)


#: ``date``, ``time``, ``datetime`` and ``timedelta``, in that order.
_DateClasses = tuple[type | None, type | None, type | None, type | None]


def _field(cls: typing.Any, name: str, value: typing.Any) -> typing.Any:
    """Read a field of a value through the descriptor of a built-in class."""
    descriptor: typing.Any = _field_descriptor(cls, name)
    return descriptor.__get__(value)


def _field_descriptor(cls: typing.Any, name: str) -> typing.Any:
    """Return the descriptor of a field of a built-in date or time class.

    It is the one of the first class in the MRO whose namespace holds the
    name, so a subclass that replaced the class in the ``datetime`` module,
    as ``freezegun.freeze_time`` replaces ``datetime.date`` and
    ``datetime.datetime``, is passed over to the class that defines the
    field (TIME-R13-FG-02).

    >>> import datetime
    >>> class Fake(datetime.date):
    ...     pass
    >>> _field_descriptor(Fake, 'year') is vars(datetime.date)['year']
    True
    """
    return class_attribute(cls, name)


def _numbers(
    value: typing.Any, fields: typing.Any, names: tuple[str, ...]
) -> list[str]:
    """Return stored int fields as ``int.__repr__`` writes them.

    The text is compared with ``'0'`` instead of asking a field for its
    truth: the pure Python ``datetime`` of PyPy stores an int subclass as it
    is given, and its ``__bool__`` is code of the caller. ``int.__repr__``
    raises for anything but an int.
    """
    return [int.__repr__(_field(fields, name, value)) for name in names]


def _timedelta_text(value: typing.Any, classes: _DateClasses) -> str:
    """Return a ``timedelta`` as its ``repr`` writes it, from stored fields."""
    numbers: list[str] = _numbers(value, classes[3], _DELTA_NAMES)
    parts: list[str] = [
        f'{name}={number}'
        for name, number in zip(_DELTA_NAMES, numbers, strict=True)
        if number != '0'
    ]
    return f'{_class_name(value, classes)}({", ".join(parts) or "0"})'


def _tzinfo_text(tzinfo: typing.Any, label: '_DateLabel') -> str:
    """Return the ``tzinfo`` of a date or a time without asking it anything.

    It is never asked for its ``repr`` or its offset. The UTC zone and any
    other zone of the exact class ``datetime.timezone`` are written from the
    offset and the name they store, every other zone by its type.
    """
    # None where the module holds no such class, which no zone is of.
    timezone: typing.Any = module_class('datetime', 'timezone')
    if type(tzinfo) is not timezone:
        return type_label(tzinfo)
    if tzinfo is timezone.utc:
        return 'datetime.timezone.utc'
    # The offset, and the name only if the zone was made with one.
    stored: tuple[typing.Any, ...] = timezone.__getinitargs__(tzinfo)
    offset: typing.Any = stored[0]
    parts: list[str] = [
        _timedelta_text(offset, label.classes)
        if _writes_offset(offset, label)
        else type_label(offset)
    ]
    parts += [str.__repr__(name) for name in stored[1:]]
    return f'datetime.timezone({", ".join(parts)})'


def _time_fields(value: typing.Any, fields: typing.Any) -> list[str]:
    """Return the hour to microsecond of a time, without trailing zeros.

    ``repr`` leaves out the microseconds when they are zero, and the seconds
    as well when both are zero.
    """
    numbers: list[str] = _numbers(value, fields, _TIME_NAMES)
    while len(numbers) > 2 and numbers[-1] == '0':
        numbers.pop()
    return numbers


def _with_zone(
    value: typing.Any,
    fields: typing.Any,
    arguments: str,
    label: '_DateLabel',
) -> str:
    """Add the ``tzinfo`` and the ``fold`` to the arguments of a time.

    They come in the order of ``repr``: the C ``datetime.datetime`` writes
    ``fold`` first, the C ``datetime.time`` and the pure Python module
    write ``tzinfo`` first.
    """
    tzinfo: typing.Any = _field(fields, 'tzinfo', value)
    words: list[str] = []
    if tzinfo is not None:
        words.append(f'tzinfo={_tzinfo_text(tzinfo, label)}')
    (fold,) = _numbers(value, fields, ('fold',))
    if fold != '0':
        fold_first: bool = label.native and fields is label.classes[2]
        words.insert(0 if fold_first else len(words), f'fold={fold}')
    return arguments + ''.join(f', {word}' for word in words)


def _class_name(value: object, classes: _DateClasses) -> str:
    """Return the name a date or time ``repr`` starts with.

    ``datetime.date`` for the class itself, the qualified name for a
    subclass.
    """
    cls: type = type(value)
    if is_one_of(value, classes):
        return f'datetime.{copy_text(_read_qualname(cls))}'
    return copy_text(_read_qualname(cls))


#: The fields of a date and of a time, in the order ``repr`` writes them.
_DATE_NAMES: tuple[str, ...] = ('year', 'month', 'day')
_TIME_NAMES: tuple[str, ...] = ('hour', 'minute', 'second', 'microsecond')
_DELTA_NAMES: tuple[str, ...] = ('days', 'seconds', 'microseconds')

#: The fields that each of ``date``, ``time``, ``datetime`` and
#: ``timedelta`` defines, and which a label reads through its descriptors.
_OWN_FIELDS: tuple[tuple[str, ...], ...] = (
    _DATE_NAMES,
    (*_TIME_NAMES, 'tzinfo', 'fold'),
    (*_TIME_NAMES, 'tzinfo', 'fold'),
    _DELTA_NAMES,
)

#: The types of the descriptors that C code makes for the stored fields.
_C_FIELD_TYPES: tuple[type, ...] = (
    types.GetSetDescriptorType,
    types.MemberDescriptorType,
)


def stored_wall_clock(value: typing.Any) -> typing.Any:
    """Return the naive plain datetime of the fields that a datetime stores.

    The fields are read through the descriptors of the ``datetime`` class
    that defines them, as ``wall_clock_reader`` reads them, so neither a
    ``replace`` nor a field property of a subclass takes part. The
    ``tzinfo`` and the ``fold`` are left out.

    >>> import datetime
    >>> class Lying(datetime.datetime):
    ...     def replace(self, *args, **kwargs):
    ...         return datetime.datetime(1970, 1, 1)
    >>> stored_wall_clock(Lying(2000, 1, 2, 3, 4, 5, 6, datetime.timezone.utc))
    datetime.datetime(2000, 1, 2, 3, 4, 5, 6)
    """
    datetime: type | None = date_classes('datetime')[2]
    if datetime is None:
        raise TypeError('the datetime module holds no date classes')
    return wall_clock_reader(datetime)(value)


def wall_clock_reader(
    datetime: type,
) -> typing.Callable[[typing.Any], typing.Any]:
    """Return a function that reads the wall clock a datetime stores.

    ``datetime`` is the class that defines the fields. Their descriptors
    are looked up once, here, and the function reads the fields through
    them into a naive instance of ``datetime``, so the wall clock, the
    comparisons and the arithmetic of a caller can all use that one class
    (TIME-R25-01). Looking the descriptors up once keeps a call as fast as
    the lookup in the namespace of 4.2.2 was (TIME-R25-03).
    """
    getters: tuple[typing.Any, ...] = tuple(
        _field_descriptor(datetime, name).__get__
        for name in _DATE_NAMES + _TIME_NAMES
    )

    def read(value: typing.Any) -> typing.Any:
        """Return the naive wall clock that ``value`` stores."""
        return datetime(*[get(value) for get in getters])

    return read


def _date_text(value: typing.Any) -> str | None:
    """Return a date, time, datetime or timedelta as its ``repr`` writes it.

    The fields are read through the descriptors of the built-in classes
    that ``date_label`` has verified for the value, and a value is shown by
    its type when they cannot be. Where those are properties that read the
    instance, as on PyPy, only an instance of the built-in class itself is
    written that way, because no hook of a subclass can run for it, and a
    subclass is shown by its type. None for a value of any other type.
    """
    classes: _DateClasses = date_classes('datetime')
    date, time, datetime, timedelta = classes
    if not _of_any(value, (date, time, timedelta)):
        return None
    label: _DateLabel | None = date_label(value, classes)
    if label is None:
        return type_label(value)
    if _of(value, timedelta):
        return _timedelta_text(value, classes)
    numbers: list[str] = []
    fields: typing.Any = None
    if _of(value, time):
        fields = time
    else:
        numbers = _numbers(value, date, _DATE_NAMES)
        if _of(value, datetime):
            fields = datetime
    if fields is None:
        return f'{_class_name(value, classes)}({", ".join(numbers)})'
    numbers += _time_fields(value, fields)
    arguments: str = _with_zone(value, fields, ', '.join(numbers), label)
    return f'{_class_name(value, classes)}({arguments})'


class _Shower:
    """Write values for one error message, under one budget for containers.

    A list, a tuple or a dict is written with its own brackets, item by
    item, and never with its ``repr``. Containers are shown down to
    ``_MAX_DEPTH`` levels with at most ``_MAX_ITEMS`` items each, and one
    that was shown already, because it contains itself or is shared, is
    written as its brackets around ``...``. The budget of ``_MAX_LENGTH``
    characters is checked before each item is written.
    """

    def __init__(self, room: int = _MAX_LENGTH) -> None:
        """Start with a budget of ``room`` and no container shown."""
        self.room: int = room
        self.shown: set[int] = set()

    def show(self, value: typing.Any, depth: int) -> str:
        """Return the text of a value at ``depth`` levels of containers."""
        kind: type | None = _container_kind(value)
        if kind is not None:
            return self._container(value, kind, depth)
        try:
            text: str | None = _builtin_text(value)
            if text is None:
                text = _date_text(value)
        except Exception:
            text = None
        return type_label(value) if text is None else text

    def _container(
        self, value: typing.Any, kind: typing.Any, depth: int
    ) -> str:
        """Return the text of a list, a tuple or a dict, item by item."""
        if depth >= _MAX_DEPTH or id(value) in self.shown:
            return _SHOWN_BEFORE[kind]
        self.shown.add(id(value))
        reader: typing.Any = (
            typing.cast(typing.Any, dict.items)
            if kind is dict
            else kind.__iter__
        )
        items: typing.Any = reader(value)
        parts: list[str] = []
        item: typing.Any
        for item in items:
            if len(parts) == _MAX_ITEMS or self.room <= 0:
                parts.append('...')
                break
            # A nested container takes room for its own items while it is
            # written. Its whole text is charged once below, in their place
            # (TIME-R10-06).
            room: int = self.room
            part: str = (
                self._pair(item, depth)
                if kind is dict
                else self._item(item, depth)
            )
            if self.room <= 0 or len(part) > room:
                # The budget ran out inside this item, or its text is longer
                # than the measure promised, as escaped text is: it ends the
                # list unwritten (TIME-R20-08).
                self.room = 0
                parts.append('...')
                break
            parts.append(part)
            self.room = room - len(part) - 2
        text: str = ', '.join(parts)
        if kind is list:
            return f'[{text}]'
        if kind is dict:
            return f'{{{text}}}'
        if parts == ['...'] or len(parts) != 1:
            return f'({text})'
        return f'({text},)'

    def _pair(self, pair: typing.Any, depth: int) -> str:
        """Return the text of a dict item, with the budget checked twice.

        The key takes its room before the value is measured, so a value
        that no longer fits is never written. The caller charges the whole
        item once, so the room of the key is given back at the end.
        """
        room: int = self.room
        key: str = self._item(pair[0], depth)
        if self.room > 0:
            # A key of a tuple took room for its own items: charged once.
            self.room = room - len(key) - 2
        value: str = self._item(pair[1], depth)
        if self.room > 0:
            # The caller takes the room of the whole item.
            self.room = room
        return f'{key}: {value}'

    def _item(self, value: typing.Any, depth: int) -> str:
        """Return the text of an item, or ``...`` once the budget is gone."""
        if self.room <= 0 or _least_length(value) > self.room:
            # Not written at all: measuring is enough to know that the text
            # does not fit, and writing it could take as long as the value.
            self.room = 0
            return '...'
        return self.show(value, depth + 1)


#: Digits per bit of an int, a little below ``log10(2)``, so that the
#: digits it gives never exceed those of the int.
_DIGITS_PER_BIT: tuple[int, int] = (30102, 100000)


def _int_digits(value: int) -> int:
    """Return at most the number of digits of an int, from its bits."""
    bits: int = int.bit_length(value)
    if not bits:
        return 1
    return (bits - 1) * _DIGITS_PER_BIT[0] // _DIGITS_PER_BIT[1] + 1


#: The bytes and the digits of one word of the C ``decimal``.
_DECIMAL_WORD: tuple[int, int] = (8, 19) if sys.maxsize > 2**32 else (4, 9)
#: The words the C ``decimal`` allocates at least. Above it the allocation
#: is resized to fit the digits after every operation.
_DECIMAL_LEAST_WORDS: int = 4


def _decimal_digits(value: typing.Any) -> int:
    """Return at most the number of digits a ``Decimal`` stores.

    The C ``decimal`` allocates words for the digits, at least
    ``_DECIMAL_LEAST_WORDS`` and above that exactly as many as the digits
    need, and ``Decimal.__sizeof__`` adds them to the size of the object. The
    pure Python one of PyPy keeps its digits as text, counted through the
    slot descriptor, and a value with odd fields counts as zero because it
    is shown by its type.
    """
    if not _native(decimal.Decimal.__str__):
        fields: tuple[typing.Any, ...] | None = _decimal_fields(value)
        return 0 if fields is None else str.__len__(fields[1])
    # The size of the class, read past a metaclass. Only CPython, whose
    # ``decimal`` is C, has the descriptor.
    basicsize: int = type.__dict__['__basicsize__'].__get__(type(value))
    extra: int = decimal.Decimal.__sizeof__(value) - basicsize
    words: int = extra // _DECIMAL_WORD[0]
    if words <= _DECIMAL_LEAST_WORDS:
        # At most this many words can hold fewer digits than they fit.
        return 0
    return (words - 1) * _DECIMAL_WORD[1] + 1


def _least_length(value: typing.Any) -> int:
    """Return at most the length of the text of a value, without writing it.

    A string, a bytes, a bytearray, an int, a ``Decimal`` and a
    ``Fraction`` are measured by their built-in type, so the ``__len__`` of
    a subclass is not asked. A date, time, datetime or timedelta counts the
    name of its subclass and of its zone, and a value shown by its type the
    qualified name of the type. A bool, a float and a complex number count
    as zero, because their text is always short, and so does a value whose
    measurement fails, which only means that it is written before it is
    measured.
    """
    try:
        return _measure(value)
    except Exception:
        # Then the value is written and measured, and a recipe that fails
        # there labels it by its type.
        return 0


def _measure(value: typing.Any) -> int:
    """Return at most the length of the text of a value, by its type."""
    if value is None or _container_kind(value) is not None:
        return 0
    kind: typing.Any
    for kind in (str, bytes):
        if _is(value, kind):
            length: int = kind.__len__(value)
            return length
    if _is(value, bytearray):
        # ``bytearray.__repr__`` writes the name of a subclass.
        return bytearray.__len__(value) + str.__len__(_type_name(value))
    if _is(value, (bool, float, complex)):
        return 0
    if _is(value, int):
        return _int_digits(value)
    if _is(value, decimal.Decimal):
        return _decimal_digits(value)
    parts: tuple[typing.Any, typing.Any] | None = fraction_parts(value)
    if parts is not None:
        return _int_digits(parts[0]) + _int_digits(parts[1])
    date_length: int | None = _date_measure(value)
    if date_length is not None:
        return date_length
    # Shown by its type.
    return _qualname_length(value)


def _date_measure(value: typing.Any) -> int | None:
    """Return the length ``_date_length`` gives, None for no date or time."""
    classes: _DateClasses = date_classes('datetime')
    if not _of_any(value, (classes[0], classes[1], classes[3])):
        return None
    return _date_length(value, classes)


def _qualname_length(value: object) -> int:
    """Return the length of the qualified name of the type of a value."""
    return str.__len__(_read_qualname(type(value)))


def _date_length(value: typing.Any, classes: _DateClasses) -> int:
    """Return at most the length of the text of a date, time or timedelta.

    That is the name of a subclass and the name of the zone, measured
    before either is written, as ``_date_text`` reads them.
    """
    _, time, datetime, _ = classes
    label: _DateLabel | None = date_label(value, classes)
    if label is None:
        # Shown by its type, as ``_date_text`` does.
        return _qualname_length(value)
    length: int = 0 if is_one_of(value, classes) else _qualname_length(value)
    fields: typing.Any = None
    if _of(value, time):
        fields = time
    elif _of(value, datetime):
        fields = datetime
    if fields is None:
        return length
    tzinfo: typing.Any = _field(fields, 'tzinfo', value)
    return length + _zone_length(tzinfo, label)


def _zone_length(tzinfo: typing.Any, label: '_DateLabel') -> int:
    """Return at most the length of the text of a ``tzinfo``."""
    if tzinfo is None:
        return 0
    # None where the module holds no such class, which no zone is of.
    timezone: typing.Any = module_class('datetime', 'timezone')
    if type(tzinfo) is not timezone:
        return _qualname_length(tzinfo)
    if tzinfo is timezone.utc:
        return 0
    stored: tuple[typing.Any, ...] = timezone.__getinitargs__(tzinfo)
    offset: typing.Any = stored[0]
    length: int = (
        0 if _writes_offset(offset, label) else _qualname_length(offset)
    )
    return length + sum(str.__len__(name) for name in stored[1:])


def date_classes(module_name: str) -> _DateClasses:
    """Return ``date``, ``time``, ``datetime`` and ``timedelta`` of a module.

    These are the classes that ``repr`` writes by module. Each is the class
    in the MRO of the class of the module that defines a field of its own:
    ``year``, ``hour``, ``hour`` and ``days``. So a subclass that replaced
    one in the module, as ``freezegun.freeze_time`` replaces
    ``datetime.date`` and ``datetime.datetime``, is passed over, and an
    instance of the replacement counts as one of a subclass
    (TIME-R13-FG-03). The classes are read from the namespace of the
    module, as ``field_class`` reads them, so no hook of the module runs
    (TIME-R26-04). Each is None where it is missing, and the others are
    kept, so a label that reads none of the missing ones keeps its text
    (TIME-R27-02).

    >>> import datetime
    >>> date_classes('datetime') == (
    ...     datetime.date,
    ...     datetime.time,
    ...     datetime.datetime,
    ...     datetime.timedelta,
    ... )
    True
    """
    date, time, datetime, timedelta = [
        field_class(module_name, name, field) for name, field in _CLASS_FIELDS
    ]
    return date, time, datetime, timedelta


#: The name of each date class and a field it defines itself.
_CLASS_FIELDS: tuple[tuple[str, str], ...] = (
    ('date', 'year'),
    ('time', 'hour'),
    ('datetime', 'hour'),
    ('timedelta', 'days'),
)


class _DateLabel(typing.NamedTuple):
    """How the label of a date, time, datetime or timedelta reads it."""

    #: ``date``, ``time``, ``datetime`` and ``timedelta``, as resolved.
    classes: _DateClasses
    #: What ``label_kinds`` verified each of them as.
    kinds: tuple[str | None, ...]
    #: Whether the classes the value is read through are C classes.
    native: bool


def date_label(value: typing.Any, classes: _DateClasses) -> _DateLabel | None:
    """Return how to read a value of the date classes, or None.

    Only the classes whose descriptors the label of the value reads have
    to be verified: ``timedelta`` for a timedelta, ``time`` for a time,
    ``date`` for a date, and ``date`` and ``datetime`` for a datetime. A
    class that fails, while the label reads none of its fields, keeps no
    other value from its label (TIME-R26-03). None where one of them
    fails, or where they are pure Python classes and the value is of a
    subclass, so the value is shown by its type. ``_date_text`` and
    ``_date_length`` both ask here, so the measure and the text agree.
    """
    read: tuple[int, ...] = _read_classes(value, classes)
    kinds: tuple[str | None, ...] = label_kinds(classes)
    if any(kinds[index] is None for index in read):
        return None
    native: bool = all(kinds[index] == 'c' for index in read)
    if not native and not is_one_of(value, classes):
        return None
    return _DateLabel(classes, kinds, native)


def _read_classes(value: typing.Any, classes: _DateClasses) -> tuple[int, ...]:
    """Return the indexes of the date classes whose fields a label reads.

    A date needs ``datetime`` as well where that class is missing, since
    the value could be a datetime that would be written as a date.
    """
    _, time, datetime, timedelta = classes
    if _of(value, timedelta):
        return (3,)
    if _of(value, time):
        return (1,)
    if datetime is None or _of(value, datetime):
        return (0, 2)
    return (0,)


def _of(value: typing.Any, cls: type | None) -> bool:
    """Tell whether a value is of a class that was resolved, by its type."""
    return cls is not None and _is(value, cls)


def _of_any(value: typing.Any, classes: tuple[type | None, ...]) -> bool:
    """Tell whether a value is of one of the classes that were resolved."""
    return any(_of(value, cls) for cls in classes)


def _writes_offset(offset: object, label: _DateLabel) -> bool:
    """Tell whether the offset of a zone is written from its fields.

    That is so for an exact ``timedelta`` whose class is verified.
    """
    return type(offset) is label.classes[3] and label.kinds[3] is not None


def label_kinds(classes: _DateClasses) -> tuple[str | None, ...]:
    """Return what each of the date classes is verified as.

    ``'c'`` for a C class, ``'pure'`` for a class of the pure Python
    module, and None for a class that cannot be verified, so a label
    shows a value read through it by its type and no field descriptor of
    a caller's class runs while an error message is built (TIME-R25-02).
    A C class is, by identity, the one ``date_classes`` resolves from the
    loaded C module ``_datetime``, and each of its fields is a descriptor
    that C code made for that class itself, as ``__objclass__`` tells.
    Such a descriptor reads the stored value in C. A class of the pure
    Python module, as on PyPy, derives from none of the C classes and
    holds each field as a ``property`` in its own namespace, and is defined
    by the stdlib module, as ``_pure_stdlib_class`` checks. So a class
    that took the place of one in the ``datetime`` module and inherits or
    replaces part of the fields, or defines them all, is neither. Each
    class is verified on its own (TIME-R26-03).
    """
    # Read from the namespace of the C module, each None where it is not
    # loaded or misses the class (TIME-R26-04, TIME-R27-02).
    c_classes: _DateClasses = date_classes('_datetime')
    return tuple(
        _class_kind(cls, index, c_classes) for index, cls in enumerate(classes)
    )


def _class_kind(
    cls: type | None, index: int, c_classes: _DateClasses
) -> str | None:
    """Return what one date class is verified as, as ``label_kinds`` tells.

    ``index`` is the place of the class in ``date``, ``time``,
    ``datetime`` and ``timedelta``, and ``c_classes`` are those of the C
    module, each None where it is missing. A missing class is None.
    """
    if cls is None:
        return None
    c_cls: type | None = c_classes[index]
    namespace: typing.Any = _read_namespace(cls)
    descriptors: list[object] = [
        namespace.get(name) for name in _OWN_FIELDS[index]
    ]
    if cls is c_cls:
        native: bool = all(_c_field_of(field, cls) for field in descriptors)
        return 'c' if native else None
    if any(known is not None and has_base(cls, known) for known in c_classes):
        return None
    pure: bool = all(type(field) is property for field in descriptors)
    return 'pure' if pure and _pure_stdlib_class(cls, index) else None


#: The modules that define the pure Python date classes: ``datetime``
#: itself, as on PyPy and before Python 3.12, and ``_pydatetime`` after.
_PURE_MODULES: tuple[str, ...] = ('datetime', '_pydatetime')


def _pure_stdlib_class(cls: type, index: int) -> bool:
    """Tell whether a class is the pure Python date class of the stdlib.

    The shape of its fields alone does not tell, because any class can
    hold properties by those names (TIME-R27-01). The ``__module__`` in
    its own namespace is an exact ``str`` naming ``datetime`` or
    ``_pydatetime``, and that module, read by its namespace as
    ``field_class`` reads it, defines the class by that name itself, also
    past a subclass that replaced it there, as ``freezegun`` does. A class
    defined anywhere else is not, so its properties never run for a label.
    """
    module_name: object = _read_namespace(cls).get('__module__')
    name, field = _CLASS_FIELDS[index]
    return (
        type(module_name) is str
        and any(module_name == known for known in _PURE_MODULES)
        and field_class(module_name, name, field) is cls
    )


def _c_field_of(descriptor: object, cls: type) -> bool:
    """Tell whether C code made a descriptor for a field of ``cls``."""
    return (
        any(type(descriptor) is kind for kind in _C_FIELD_TYPES)
        and typing.cast(typing.Any, descriptor).__objclass__ is cls
    )


#: The namespace of a module, read through the descriptor of ``ModuleType``.
_read_module_dict: typing.Any = vars(types.ModuleType)['__dict__'].__get__


def module_class(module_name: str, name: str) -> type | None:
    """Return the class ``name`` that a loaded module holds, or None.

    Only an exact module of ``sys.modules`` is read, and only through its
    namespace, whose keys are compared as exact ``str`` one by one, so
    neither a module ``__getattr__`` nor the ``__eq__`` of a key runs.
    None where the module is not loaded, is no exact module, or holds no
    class by that name, such as a ``unittest.mock`` object in its place
    (TIME-R26-01).

    >>> import datetime
    >>> module_class('datetime', 'date') is datetime.date
    True
    >>> module_class('datetime', 'spam'), module_class('no.such.module', 'x')
    (None, None)
    """
    module: object = sys.modules.get(module_name)
    if type(module) is not types.ModuleType:
        return None
    key: object
    value: object
    for key, value in _read_module_dict(module).items():
        if type(key) is str and key == name:
            return (
                typing.cast(type, value)
                if issubclass(type(value), type)
                else None
            )
    return None


def field_class(module_name: str, name: str, field: str) -> type | None:
    """Return the class that defines ``field`` for a class of a module.

    That is the first class in the MRO of the class ``name`` of the module,
    as ``module_class`` reads it, whose namespace holds ``field``, so a
    subclass that replaced the class in the module is passed over. None
    where there is no such class.

    >>> import datetime
    >>> field_class('datetime', 'datetime', 'hour') is datetime.datetime
    True
    """
    cls: type | None = module_class(module_name, name)
    if cls is None:
        return None
    return next(
        (base for base in _read_mro(cls) if field in _read_namespace(base)),
        None,
    )


def is_one_of(value: object, classes: tuple[type | None, ...]) -> bool:
    """Tell whether the type of a value is one of ``classes``, by identity.

    ``type(value) in classes`` compares the classes with ``==``, which the
    metaclass of the type of a caller's value can define, and ``in`` a set
    asks its ``hash`` as well. A check by identity asks neither.

    >>> is_one_of(True, (int, float)), is_one_of(1.5, (int, float))
    (False, True)
    """
    cls: type = type(value)
    return any(cls is known for known in classes)


def _container_kind(value: typing.Any) -> type | None:
    """Return ``list``, ``tuple`` or ``dict`` for a value of one, or None."""
    kind: type
    for kind in (list, tuple, dict):
        if _is(value, kind):
            return kind
    return None


def describe(value: typing.Any) -> str:
    """Return the text of a value for an error message, without its hooks.

    Building the message never runs code of the caller: a ``__repr__`` can
    raise or change the value, and an error raised while the message is
    built replaces the error it belongs to. A value of a built-in scalar
    type, a subclass included, is written by the method of that type, which
    reads the stored value. ``None``, ``bool``, ``int``, ``float``,
    ``complex``, ``str``, ``bytes`` and ``bytearray`` that way, an int too
    long to write as ``<int of 14000 bits>``, a ``Decimal`` as
    ``Decimal('1.5')``, a ``Fraction`` as ``Fraction(1, 2)`` from the
    numerator and denominator it stores, or as ``<Fraction with too many
    digits to show>`` when a part is too long to write. A date, time,
    datetime or timedelta is written as its ``repr`` would, from its stored
    fields, with its ``tzinfo`` written without asking it anything and a
    ``timezone`` written as it was made. A list, a tuple or a dict is
    written item by item, within a budget. Each item is measured before it
    is written, and the items from the first one that does not fit are
    left out unwritten, as ``[1, ...]``.
    Every other value is shown by its type, as ``<Name object>``, and so is
    a value whose own recipe fails.

    Args:
        value: The value an error message is about.

    Returns:
        The text of the value, or its type in angle brackets.

    >>> describe(2.5)
    '2.5'
    >>> describe([1, 'a', (2,)])
    "[1, 'a', (2,)]"
    >>> class Unprintable:
    ...     def __repr__(self) -> str:
    ...         raise ValueError('Exceeds the limit for integer conversion')
    >>> describe(Unprintable())
    '<Unprintable object>'
    """
    text: str = _Shower().show(value, 0)
    if _container_kind(value) is None:
        return text
    # The brackets and the `...` of the items left out are written past
    # the budget of the items. A text that is too long for them is written
    # again with less room for the items, so whole items are left out and
    # no text is cut in its middle (TIME-R20-08). Each pass leaves out at
    # least one more character of items, and no room leaves none.
    room: int = _MAX_LENGTH
    while len(text) > _MAX_LENGTH and room > 0:
        room = max(room - (len(text) - _MAX_LENGTH), 0)
        text = _Shower(room).show(value, 0)
    return text


def stored_number(value: typing.Any) -> typing.Any:
    """Return an int or a float of any subclass as the plain one it stores.

    The sums and the comparisons of a float or an int read the value that
    is stored in it. ``float()``, and ``math.isfinite`` on PyPy, ask a
    subclass for its own ``__float__`` instead, which can say something
    else. ``float.__float__`` and the sum of ``int`` itself read the stored
    value, so a check that goes through this function sees what the
    arithmetic sees. ``int.__index__`` is not used for an int: PyPy hands it
    to the ``__index__`` of the subclass. Every other value is returned as
    it is.

    >>> class Lying(float):
    ...     def __float__(self) -> float:
    ...         return float('inf')
    >>> stored_number(Lying(2.0))
    2.0
    >>> type(stored_number(True))
    <class 'int'>
    >>> stored_number('text')
    'text'
    """
    if _is(value, float):
        return float.__float__(value)
    if _is(value, int):
        return int.__add__(value, 0)
    return value


#: The descriptors of ``type`` itself for the bases and the namespace of a
#: class. A metaclass cannot change what they read.
_read_mro: typing.Any = type.__dict__['__mro__'].__get__
_read_namespace: typing.Any = type.__dict__['__dict__'].__get__


def type_has(cls: type, name: str) -> bool:
    """Tell whether a class or one of its bases defines ``name``.

    The namespaces of the classes are read directly, so neither a
    ``__getattribute__`` nor a ``__getattr__`` of a metaclass takes part,
    where ``hasattr`` on the class would run them.

    >>> type_has(int, '__index__'), type_has(float, '__index__')
    (True, False)
    """
    return any(name in _read_namespace(base) for base in _read_mro(cls))


def class_attribute(cls: type, name: str) -> object:
    """Return the value a class or its first base with the name stores.

    The value is the one stored, as ``__dict__`` holds it, from the first
    class in the MRO whose namespace has the name. Neither a
    ``__getattribute__`` nor a ``__getattr__`` of a metaclass takes part,
    where ``getattr`` on the class would run them. None when no class has
    the name.

    >>> class_attribute(bool, '__add__') is int.__dict__['__add__']
    True
    >>> class_attribute(int, 'spam') is None
    True
    """
    base: type
    for base in _read_mro(cls):
        namespace: typing.Any = _read_namespace(base)
        if name in namespace:
            value: object = namespace[name]
            return value
    return None


def has_base(cls: type, base: type) -> bool:
    """Tell whether a class is ``base`` or derives from it, by its MRO.

    The classes are compared by identity, so no ``__subclasscheck__`` and
    no ``__eq__`` of a metaclass runs.

    >>> has_base(bool, int), has_base(int, bool)
    (True, False)
    """
    return any(known is base for known in _read_mro(cls))


#: The slots a ``Fraction`` stores its numerator and denominator in.
_FRACTION_SLOTS: tuple[str, str] = ('_numerator', '_denominator')
#: The ``Fraction`` classes recognised so far, each with the two slot
#: descriptors it was recognised by. A class is added once, the first time
#: a value of it is checked, and its values are read through those
#: descriptors from then on, whatever its namespace holds later.
_fraction_classes: list[tuple[type, typing.Any, typing.Any]] = []


def fraction_class(value: object) -> type | None:
    """Return the ``Fraction`` class that the type of a value derives from.

    A ``Fraction`` is an instance of a class defined in a ``fractions``
    module, the one in ``sys.modules`` or any other load of it, that keeps
    its numerator and denominator in the slots ``_numerator`` and
    ``_denominator``. The bases and the namespaces of the type are read
    directly, so no hook of a metaclass runs: ``issubclass`` against the
    abstract ``Fraction`` would hash the class for the cache of ``ABCMeta``,
    and a class of a second load of ``fractions`` is no subclass of the
    first. None for a value of any other type.

    >>> import fractions
    >>> fraction_class(fractions.Fraction(1, 2)) is fractions.Fraction
    True
    >>> fraction_class(0.5) is None
    True
    """
    entry: tuple[type, typing.Any, typing.Any] | None = _fraction_entry(value)
    return None if entry is None else entry[0]


def _fraction_entry(
    value: object,
) -> tuple[type, typing.Any, typing.Any] | None:
    """Return the ``Fraction`` class of a value with its slot descriptors.

    A class that was recognised before is found by identity, with the
    descriptors that were checked then: a descriptor that replaces a slot
    in its namespace later is never called (TIME-FINAL-05).
    """
    return _fraction_class_entry(type(value))


def _fraction_class_entry(
    cls: type,
) -> tuple[type, typing.Any, typing.Any] | None:
    """Return the ``Fraction`` class a class derives from, with its slots."""
    base: type
    for base in _read_mro(cls):
        entry: tuple[type, typing.Any, typing.Any]
        for entry in _fraction_classes:
            if entry[0] is base:
                return entry
        slots: tuple[typing.Any, typing.Any] | None = _fraction_slots(base)
        if slots is not None:
            entry = (base, slots[0], slots[1])
            _fraction_classes.append(entry)
            return entry
    return None


def _fraction_slots(cls: type) -> tuple[typing.Any, typing.Any] | None:
    """Return the slot descriptors of a ``Fraction`` of a ``fractions`` module.

    The module named in its namespace is ``fractions``, and the slot
    descriptors of ``_numerator`` and ``_denominator`` in its namespace are
    its own, as ``__slots__`` makes them. None for any other class.
    """
    namespace: typing.Any = _read_namespace(cls)
    module: object = namespace.get('__module__')
    if type(module) is not str or module != 'fractions':
        return None
    slots: list[typing.Any] = []
    name: str
    for name in _FRACTION_SLOTS:
        slot: typing.Any = namespace.get(name)
        if not (
            type(slot) is types.MemberDescriptorType
            and slot.__objclass__ is cls
            and slot.__name__ == name
        ):
            return None
        slots.append(slot)
    return slots[0], slots[1]


def fraction_parts(value: object) -> tuple[typing.Any, typing.Any] | None:
    """Return the numerator and denominator a ``Fraction`` stores.

    They are read through the slot descriptors that its ``Fraction`` class
    was recognised by, so no property of a subclass runs, and neither does
    a descriptor that replaced a slot of the class later. None for a value
    that is no ``Fraction``, as ``fraction_class`` tells.

    >>> import fractions
    >>> fraction_parts(fractions.Fraction(6, 4)), fraction_parts(1)
    ((3, 2), None)
    """
    entry: tuple[type, typing.Any, typing.Any] | None = _fraction_entry(value)
    if entry is None:
        return None
    return entry[1].__get__(value), entry[2].__get__(value)


def new_fraction(numerator: typing.Any, denominator: typing.Any) -> typing.Any:
    """Return a plain ``Fraction`` of two ints, made through its slots.

    The ``Fraction`` of ``sys.modules`` is made without its constructor,
    which assigns its slots by name: a descriptor that replaced a slot of
    the class later would run there, or refuse the assignment. The value
    is stored through the slot descriptors the class was recognised by
    instead, in lowest terms with a positive denominator, as the
    constructor stores it (TIME-R20-07). Parts that are no ints, and a
    class that is not recognised, go through the constructor.

    Raises:
        ZeroDivisionError: If the denominator is zero.

    >>> new_fraction(6, -4)
    Fraction(-3, 2)
    """
    import fractions

    entry: tuple[type, typing.Any, typing.Any] | None = _fraction_class_entry(
        fractions.Fraction
    )
    if entry is None or not (_is(numerator, int) and _is(denominator, int)):
        return fractions.Fraction(numerator, denominator)
    top: int = int.__add__(numerator, 0)
    bottom: int = int.__add__(denominator, 0)
    if not bottom:
        raise ZeroDivisionError(f'Fraction({top}, 0)')
    common: int = math.gcd(top, bottom)
    if bottom < 0:
        common = -common
    copy: typing.Any = object.__new__(fractions.Fraction)
    entry[1].__set__(copy, top // common)
    entry[2].__set__(copy, bottom // common)
    return copy


#: The methods that ``float()`` converts a number with, in the order it
#: tries them. Without one, it reads the value as text.
_NUMBER_METHODS: tuple[str, ...] = ('__float__', '__index__')


def converts_as_number(value: object) -> bool:
    """Tell whether the type of a value converts it as a number.

    ``float()`` asks the type for ``__float__`` and then ``__index__``, and
    without either it reads text and other buffers, such as a
    ``memoryview``, as a number. A value is a number here when its type has
    one of the two methods. Text never is, even of a subclass with such a
    method. Every int, float, ``Decimal`` and ``Fraction`` is a number,
    and an object that only orders itself is not. A complex number is no
    real number, so it is not one either, also of a subclass that adds a
    ``__float__`` (TIME-R10-04).

    >>> converts_as_number(decimal.Decimal('0.5'))
    True
    >>> converts_as_number('0.5')
    False
    >>> converts_as_number(memoryview(b'2'))
    False
    >>> converts_as_number(1j)
    False
    """
    return not _is(value, (str, bytes, bytearray, complex)) and any(
        type_has(type(value), method) for method in _NUMBER_METHODS
    )


def snapshot(value: typing.Any) -> typing.Any:
    """Return the number that a value stands for, read once and exactly.

    The checks of an argument and the arithmetic after them use this plain
    value, so the comparisons, ``__float__`` or ``__bool__`` of a subclass
    are not asked again and again, and cannot answer differently each time.
    An int, a float or a complex number of any subclass is the plain one it
    stores, a ``Decimal`` of a subclass a plain copy of its stored value,
    and every ``Fraction`` a new plain one made from the numerator and the
    denominator it stores. A value of another type is converted once, as
    ``float()`` would: through ``__index__`` when its type has only that
    method, else through ``float()`` itself.

    Raises:
        TypeError: If ``float()`` does not take a value of another type.

    >>> snapshot(True), snapshot(decimal.Decimal('1.50'))
    (1, Decimal('1.50'))
    """
    if _is(value, (int, float)):
        return stored_number(value)
    if _is(value, complex):
        return complex(
            _field(complex, 'real', value), _field(complex, 'imag', value)
        )
    if _is(value, decimal.Decimal):
        # An exact copy: unary plus would round in the context.
        if type(value) is decimal.Decimal:
            return value
        return decimal.Decimal(value)
    parts: tuple[typing.Any, typing.Any] | None = fraction_parts(value)
    if parts is not None:
        # The `Fraction` of `sys.modules`, also for one of another load. A
        # copy for a plain one as well: its stored numerator can be set
        # after the read, which would change the snapshot (TIME-FINAL-04).
        return new_fraction(*parts)
    cls: type = type(typing.cast(object, value))
    if type_has(cls, '__index__') and not type_has(cls, '__float__'):
        return int.__add__(operator.index(value), 0)
    return float(value)


def is_plain(value: object) -> bool:
    """Tell whether a value is of a built-in number type, not a subclass.

    Such a value is plain as it is. The type is compared by identity, so
    the metaclass of a caller's type is asked nothing.

    >>> is_plain(1), is_plain(True), is_plain(decimal.Decimal(1))
    (True, False, True)
    """
    cls: type = type(value)
    return (
        cls is int or cls is float or cls is complex or cls is decimal.Decimal
    )


def plain_number(value: typing.Any) -> typing.Any:
    """Return a value of a built-in number type as the plain one it stores.

    An int, a float, a complex number, a ``Decimal`` or a ``Fraction`` of
    any subclass goes through ``snapshot``, so its own comparisons,
    ``__float__`` and ``__bool__`` are never asked. Every other value is
    returned as it is: a number of another class has no stored value to
    read, and keeps its own arithmetic and ordering.

    >>> class Lying(int):
    ...     def __lt__(self, other: object) -> bool:
    ...         return True
    >>> plain_number(Lying(2)) < 1
    False
    >>> plain_number('text')
    'text'
    """
    if is_plain(value):
        return value
    if _is(value, (int, float, complex, decimal.Decimal)):
        return snapshot(value)
    if fraction_class(value) is not None:
        return snapshot(value)
    return value


def is_nan(value: typing.Any) -> bool:
    """Tell whether a number is nan, without comparing a ``Decimal``.

    A ``Decimal`` is asked by its own method: in the default context an
    ordered comparison with a nan raises ``decimal.InvalidOperation``, and
    for a signalling nan ``==`` and ``!=`` raise it as well. A float is
    read by ``math.isnan``, a complex number is nan when either part is, and
    an int or a ``Fraction`` is never nan. A float is the one it stores,
    whatever its ``__float__`` says. A value of another type that converts
    as a number is converted once with ``snapshot``, so a numpy scalar is
    read as the float it gives, and any other value is no number and so is
    not nan.

    Args:
        value: The value to check, of any type.

    >>> is_nan(float('nan'))
    True
    >>> is_nan(decimal.Decimal('sNaN'))
    True
    >>> is_nan(decimal.Decimal('Infinity'))
    False
    >>> is_nan(complex(0, float('nan')))
    True
    >>> is_nan(2), is_nan('nan')
    (False, False)
    """
    if _is(value, decimal.Decimal):
        return decimal.Decimal.is_nan(value)
    if _is(value, float):
        return math.isnan(float.__float__(value))
    if _is(value, complex):
        return math.isnan(_field(complex, 'real', value)) or math.isnan(
            _field(complex, 'imag', value)
        )
    # An int and a `Fraction` are told by their class, without asking an
    # abstract class such as `numbers.Rational`, whose cache would hash the
    # class of the value and so run the `__hash__` of its metaclass
    # (TIME-R9-7). A rational of another class, one registered with
    # `numbers.Rational` included, converts to a float that is never nan.
    if (
        _is(value, int)
        or fraction_class(value) is not None
        or not converts_as_number(value)
    ):
        return False
    try:
        number: typing.Any = snapshot(value)
    except (TypeError, ValueError, OverflowError):
        # No number after all, or one beyond the float range, which no nan
        # is. The check that converts it raises.
        return False
    return is_nan(number)
