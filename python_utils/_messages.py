"""Labels of caller-supplied values for the error messages of this package.

An error message names the value that was refused. Writing that value must
never run code of the caller: a ``__repr__``, a ``__getattribute__`` or a
metaclass of the caller can raise, record or change something, and the
error being reported would be lost with it. So a value is labelled per
type, through the methods and descriptors of the builtin class that holds
its state, never through an attribute lookup on the value itself and never
through ``isinstance``, which asks the value for its ``__class__``:

- ``None``, ``bool``, ``int``, ``float``, ``complex``, ``str``, ``bytes``
  and ``bytearray``, subclasses included: the ``__repr__`` of the builtin
  class. An int with more digits than ``sys.get_int_max_str_digits()``
  allows is described by its size.
- ``decimal.Decimal``: ``Decimal('<text>')`` with ``Decimal.__str__`` of the
  C ``decimal``. The ``__str__`` of the pure Python ``decimal`` of PyPy reads
  the digits through attribute lookup and the current context, so there only
  an exact ``Decimal`` is written, formatted from its four stored fields,
  when they are plain builtins in range: an exponent of at most six digits
  and no more digits than ``sys.get_int_max_str_digits()`` allows.
- ``fractions.Fraction``, of any load of ``fractions``: ``Fraction(n, d)``
  from the slots that hold the numerator and the denominator, or
  ``<Fraction with too many digits to show>`` when CPython refuses to
  write a part, as 4.2.2 wrote it.
- ``datetime.date``, ``time``, ``datetime`` and ``timedelta``: their fields,
  written as their builtin ``repr`` writes them. Where the fields are Python
  properties, as in the pure Python ``datetime`` of PyPy, only the exact
  classes are written this way, from the slots the properties read. A
  ``tzinfo`` is never asked anything: it is ``datetime.timezone.utc``, a
  ``datetime.timezone`` written from the offset and the name it was made
  with, or labelled by its type.
- The classes of ``decimal`` and ``datetime`` are taken from the module,
  where the caller can put classes of their own, so their fields are read
  only through a getter of a class written in C or a slot, and only a
  method of a class written in C is called.
- ``list``, ``tuple`` and ``dict``, subclasses included: their items, each
  labelled the same way, at most two containers deep, at most eight items
  per container and at most 200 characters in all. A container that is
  already being labelled, or was labelled before, is ``[...]``, ``(...)``
  or ``{...}``.
- Anything else, and any value whose recipe raises: ``<QualName object>``,
  with the qualified name of its type read without the metaclass, or
  ``<object>`` if even that fails.
"""

import sys
import types
import typing
import weakref

#: The descriptors of ``type`` that read the qualified name, the name and
#: the method resolution order of a class. A metaclass cannot intercept
#: them. They are module attributes so that a test can make one fail.
_QUALNAME: typing.Any = type.__dict__['__qualname__']
_NAME: typing.Any = type.__dict__['__name__']
_MRO: typing.Any = type.__dict__['__mro__']
#: The namespace of a class, read without its metaclass (review CVF-R10-05).
_NAMESPACE: typing.Any = type.__dict__['__dict__']
#: The bytes and the decimal digits of one word of the C ``decimal``. Its
#: ``Decimal.__sizeof__`` adds the words it allocated for the digits.
_WORD: tuple[int, int] = (8, 19) if sys.maxsize > 2**32 else (4, 9)
#: The words the C ``decimal`` of CPython allocates at least, which can hold
#: fewer digits. Above it the allocation fits the digits.
_LEAST_WORDS: int = 4

#: The C method ``__getinitargs__`` of ``datetime.timezone``.
_ArgumentsReader: typing.TypeAlias = typing.Callable[
    [object], tuple[typing.Any, ...]
]

#: A plain function, which a caller can give any ``__objclass__``.
_FUNCTION: type = types.FunctionType

#: The types of a method that C code defines for its class. PyPy makes
#: both plain functions, which are not trusted, so there none is left.
_C_METHOD_TYPES: tuple[type, ...] = tuple(
    kind
    for kind in (types.WrapperDescriptorType, types.MethodDescriptorType)
    if kind is not _FUNCTION
)


class _CMethod(typing.Protocol):
    """A slot wrapper or a method descriptor, which names its class."""

    __objclass__: type


#: The containers that are labelled item by item, with their brackets.
_BRACKETS: tuple[tuple[type, str, str], ...] = (
    (list, '[', ']'),
    (tuple, '(', ')'),
    (dict, '{', '}'),
)

#: The methods of the builtin containers that read the stored items, so
#: that an override in a subclass plays no part.
_DICT_LEN: typing.Callable[[typing.Any], int] = vars(dict)['__len__']
_DICT_ITEMS: typing.Callable[
    [typing.Any], typing.Iterable[tuple[object, object]]
] = vars(dict)['items']
_LIST_LEN: typing.Callable[[typing.Any], int] = vars(list)['__len__']
_LIST_ITEM: typing.Callable[[typing.Any, int], object] = vars(list)[
    '__getitem__'
]
_TUPLE_LEN: typing.Callable[[typing.Any], int] = vars(tuple)['__len__']
_TUPLE_ITEM: typing.Callable[[typing.Any, int], object] = vars(tuple)[
    '__getitem__'
]

#: A container this deep, counted from zero, is not opened.
_DEPTH: int = 2
#: The items of one container that are labelled. More are ``...``.
_ITEMS: int = 8
#: The characters that a container label may have in all.
_LENGTH: int = 200
#: What stands for the items that are not labelled.
_MORE: str = '...'
#: The room that ``, ...`` needs after an item.
_MORE_ROOM: int = len(', ' + _MORE)
#: The shortest container label: ``[...]``.
_SHORTEST: int = len('[' + _MORE + ']')
#: The room of a label outside any container, which is written in full.
_UNBOUNDED: int = sys.maxsize

#: The fields of the datetime classes, read from the class of the module.
_DATE_FIELDS: tuple[str, ...] = ('year', 'month', 'day')
_TIME_FIELDS: tuple[str, ...] = (
    'hour',
    'minute',
    'second',
    'microsecond',
    'tzinfo',
    'fold',
)
_DATETIME_FIELDS: tuple[str, ...] = _DATE_FIELDS + _TIME_FIELDS
_DELTA_FIELDS: tuple[str, ...] = ('days', 'seconds', 'microseconds')


def shown(value: object) -> str:
    """Return the label of a value for an error message.

    No code of the caller runs, so the label can neither raise nor change
    anything. A value that is no container is labelled in full, as its
    ``repr`` would write it, except an int beyond the int string limit.

    >>> shown(5), shown('5'), shown([1, (2,), {3: None}])
    ('5', "'5'", '[1, (2,), {3: None}]')
    >>> shown(b'spam'), shown(bytearray(b'eggs'))
    ("b'spam'", "bytearray(b'eggs')")
    >>> shown(list(range(20)))
    '[0, 1, 2, 3, 4, 5, 6, 7, ...]'
    >>> class Spam:
    ...     def __repr__(self) -> str:
    ...         raise RuntimeError('no repr')
    >>> shown(Spam())
    '<Spam object>'
    """
    mro: tuple[type, ...] = _MRO.__get__(type(value))
    brackets: tuple[type, str, str] | None = _brackets(mro)
    if brackets is not None:
        return _container(value, brackets, 0, _LENGTH, {})

    return _scalar(value, mro)


def shown_number(value: object) -> str:
    """Return the label of a number as ``str`` writes it.

    A ``Decimal`` is written without its type, ``Decimal('-5.0')`` as
    ``-5.0``, and a ``Fraction`` as ``n/d``, or ``n`` for a whole number.
    Everything else gets the label of ``shown``.

    >>> import decimal, fractions
    >>> shown_number(decimal.Decimal('-5.0')), shown_number(2.5)
    ('-5.0', '2.5')
    >>> (
    ...     shown_number(fractions.Fraction(1, 2)),
    ...     shown_number(fractions.Fraction(3)),
    ... )
    ('1/2', '3')
    """
    mro: tuple[type, ...] = _MRO.__get__(type(value))
    decimal_class: type | None = _loaded('decimal', 'Decimal')
    try:
        if decimal_class is not None and _has(mro, decimal_class):
            return _decimal_text(value, decimal_class)
        fraction_class: type | None = fraction_class_of(mro)
        if fraction_class is not None:
            parts: tuple[str, str] | None = _fraction_parts(
                value, fraction_class
            )
            if parts is None:
                return _too_many_digits(value)

            numerator, denominator = parts
            if denominator == '1':
                return numerator
            return f'{numerator}/{denominator}'
    except Exception:
        return type_label(value)

    return shown(value)


def type_name(value: object) -> str:
    """Return the name of the type of a value, without its metaclass.

    >>> type_name(b'')
    'bytes'
    """
    return str.__str__(_NAME.__get__(type(value)))


def type_label(value: object) -> str:
    """Return ``<QualName object>`` for the type of a value.

    The qualified name is read with the descriptor of ``type``, so neither
    the value nor a metaclass is asked. Should even that fail, the label is
    ``<object>``.

    >>> type_label(3.5)
    '<float object>'
    """
    try:
        name: str = str.__str__(_QUALNAME.__get__(type(value)))
    except Exception:
        return '<object>'

    return f'<{name} object>'


class _NoRoomError(Exception):
    """A fragment of a label is longer than the room left for the label."""


def _fit(length: int, room: int) -> None:
    """Raise ``_NoRoomError`` for a fragment that cannot fit in ``room``.

    The length is measured before the fragment is written, so a fragment
    that is cut costs no work in proportion to its size (review
    R9-ERROR-05).
    """
    if length > room:
        raise _NoRoomError


def _name_length(value: object) -> int:
    """Return the length of the name of the type of a value."""
    return str.__len__(_NAME.__get__(type(value)))


def _type_label_within(value: object, room: int) -> str:
    """Return ``type_label`` of a value if its qualified name fits."""
    length: int
    try:
        length = str.__len__(_QUALNAME.__get__(type(value)))
    except Exception:
        # ``type_label`` writes ``<object>`` then.
        length = 0
    _fit(length + len('< object>'), room)
    return type_label(value)


def _has(mro: tuple[type, ...], base: type) -> bool:
    """Tell whether ``base`` is in ``mro``, compared by identity.

    ``in`` would compare the classes with ``==``, which a metaclass can
    define.
    """
    return any(entry is base for entry in mro)


#: The classes that ``fraction_class_of`` recognised, by their ``id``. Their
#: namespaces hold only exact ``str`` keys, which is checked once per class:
#: ``setattr`` on a class stores the name as an exact ``str``, so only the
#: namespace that a class was made with can hold another key. The class is
#: held by a weak reference, compared by identity only: a dict keyed by the
#: class would hash it through its metaclass, and a strong reference would
#: keep every class alive, one per load of ``fractions`` and any class made
#: with the same name, module and slots (review CVF-R20-05). An entry goes
#: with its class, and the cache is emptied when it holds
#: ``_FRACTION_CLASSES_LIMIT`` classes.
_FRACTION_CLASSES: dict[int, weakref.ref[type]] = {}
_FRACTION_CLASSES_LIMIT: int = 16


def _known_fraction_class(cls: type) -> bool:
    """Tell whether ``fraction_class_of`` recognised ``cls`` before."""
    reference: weakref.ref[type] | None = _FRACTION_CLASSES.get(id(cls))
    return reference is not None and reference() is cls


def _remember_fraction_class(cls: type) -> None:
    """Keep a recognised class in ``_FRACTION_CLASSES`` while it lives."""
    key: int = id(cls)

    def forget(reference: weakref.ref[type]) -> None:
        # The class is gone, so no other class has its ``id`` yet. An
        # entry dropped from a full cache takes its callback with it.
        _FRACTION_CLASSES.pop(key, None)

    if len(_FRACTION_CLASSES) >= _FRACTION_CLASSES_LIMIT:
        _FRACTION_CLASSES.clear()
    _FRACTION_CLASSES[key] = weakref.ref(cls, forget)


def exact_names(namespace: typing.Any) -> bool:
    """Tell whether every key of a class namespace is an exact ``str``.

    A lookup by name compares the name with each stored key of the same
    hash, and a key of a ``str`` subclass runs its own ``__eq__`` there
    (review CVF-FINAL-01). Only the namespace a class was made with can
    hold such a key, because ``setattr`` on a class stores an exact
    ``str``. The keys are read by iteration, which compares nothing.
    """
    return all(type(key) is str for key in namespace)


def _class_entry(cls: object, name: str) -> object:
    """Return the entry ``name`` of the namespace of a library class.

    The class is read from its module, where the caller can put a class of
    its own (review PR85-R15-LABEL-CLASS-TRUST), so its namespace is only
    asked when every key is an exact ``str``, and ``None`` is returned
    otherwise. Something that is no class raises ``TypeError``.
    """
    namespace: typing.Any = _NAMESPACE.__get__(cls)
    return namespace.get(name) if exact_names(namespace) else None


def _field_reader(cls: object, name: str) -> typing.Any:
    """Return the descriptor of a library class that reads a stored field.

    A getter of a class written in C and a slot of any class read the
    stored field without running code of Python. A property or a method,
    of a class that the caller put in the module in place of the library
    class, would run the caller's code (review PR85-R15-LABEL-CLASS-TRUST),
    so anything else raises ``TypeError``, which labels the value by its
    type.
    """
    entry: object = _class_entry(cls, name)
    if not _reads_stored(entry):
        raise TypeError(f'no stored field {name}')

    return entry


def fraction_class_of(mro: tuple[type, ...]) -> type | None:
    """Return the ``fractions.Fraction`` among the classes of ``mro``.

    That is the class named ``Fraction`` of the module ``fractions`` whose
    namespace holds the two slots ``_numerator`` and ``_denominator``, of
    any load of the module: a Fraction made before
    ``importlib.reload(fractions)`` is an instance of the ``Fraction`` of
    the earlier load (review CVF-R12-01). This is the one test of this
    package that tells a Fraction (review CVF-R13-04). The classes and
    their namespaces are read through ``type``, never through a metaclass,
    and ``fractions`` is never looked up or imported. Only a class whose
    namespace has exact ``str`` keys is asked for its slots, so no key of a
    ``str`` subclass compares itself with them (review CVF-FINAL-01).
    """
    base: type
    for base in mro:
        # The name is compared with the method of ``str``, which a ``str``
        # subclass cannot override.
        if not str.__eq__(_NAME.__get__(base), 'Fraction'):
            continue

        namespace: typing.Any = _NAMESPACE.__get__(base)
        known: bool = _known_fraction_class(base)
        if not known and not exact_names(namespace):
            continue

        module: object = namespace.get('__module__')
        if (
            type(namespace.get('_numerator')) is types.MemberDescriptorType
            and type(namespace.get('_denominator'))
            is types.MemberDescriptorType
            and type(module) is str
            and str.__eq__(module, 'fractions')
        ):
            if not known:
                _remember_fraction_class(base)
            return base

    return None


def _loaded(module: str, name: str) -> type | None:
    """Return a class of a module that is loaded, or ``None``.

    A value of a class cannot exist before its module is loaded, so a
    module that nobody imported needs no import here either. A program can
    put any object in ``sys.modules``, so only an exact module is read, and
    only through its namespace, whose keys are compared as exact ``str``
    one by one: ``getattr`` would run the ``__getattribute__`` of another
    object or the ``__getattr__`` of a module subclass, and a lookup the
    ``__eq__`` of a key of a ``str`` subclass (lead review of CVF-R20-01).
    """
    namespace: dict[object, object] | None = _module_namespace(module)
    if namespace is None:
        return None

    key: object
    value: object
    for key, value in namespace.items():
        if type(key) is str and key == name:
            return (
                typing.cast(type, value)
                if issubclass(type(value), type)
                else None
            )

    return None


def _loaded_classes(
    module: str, names: frozenset[str]
) -> dict[str, type] | None:
    """Return the classes ``names`` of a loaded module, read as ``_loaded``.

    The namespace is read once, and ``None`` means that the module is not
    loaded, is no exact module, or lacks one of the classes (review
    CVF-R21-02).
    """
    namespace: dict[object, object] | None = _module_namespace(module)
    if namespace is None:
        return None

    classes: dict[str, type] = {}
    key: object
    value: object
    for key, value in namespace.items():
        if type(key) is str and key in names and issubclass(type(value), type):
            classes[key] = typing.cast(type, value)

    return classes if len(classes) == len(names) else None


def _module_namespace(module: str) -> dict[object, object] | None:
    """Return the namespace of a loaded exact module, or ``None``.

    A program can put any object in ``sys.modules``, so only an exact
    ``types.ModuleType`` is read, through the getter of ``ModuleType``.
    """
    found_module: object = sys.modules.get(module)
    if type(found_module) is not types.ModuleType:
        return None

    return typing.cast(
        'dict[object, object]',
        types.ModuleType.__getattribute__(found_module, '__dict__'),
    )


def _brackets(mro: tuple[type, ...]) -> tuple[type, str, str] | None:
    """Return the container class and the brackets of a value, if any."""
    for brackets in _BRACKETS:
        if _has(mro, brackets[0]):
            return brackets

    return None


def _container(
    value: typing.Any,
    brackets: tuple[type, str, str],
    depth: int,
    room: int,
    seen: dict[int, object],
) -> str:
    """Label a list, tuple or dict in at most ``room`` characters.

    ``room`` is at least ``_SHORTEST``. ``seen`` holds every container that
    was opened, by ``id``, so a cycle or a container that is referred to
    twice is opened once. The room for an item is checked before it is
    labelled, and an item that does not fit ends the container with
    ``...``.
    """
    kind, opening, closing = brackets
    if depth >= _DEPTH or id(value) in seen:
        return f'{opening}{_MORE}{closing}'

    seen[id(value)] = value
    count: int
    entries: list[typing.Any]
    count, entries = _entries(value, kind)
    # A tuple of one item is written with a comma after the item.
    comma: str = ',' if kind is tuple and count == 1 else ''
    more: bool = count > _ITEMS
    pieces: list[str] = []
    used: int = len(opening) + len(closing)
    for index, entry in enumerate(entries):
        separator: int = 2 if pieces else 0
        last: bool = index == len(entries) - 1 and not more
        available: int = (
            room - used - separator - len(comma) - (0 if last else _MORE_ROOM)
        )
        piece: str | None = (
            _pair(entry, depth + 1, available, seen)
            if kind is dict
            else _within(entry, depth + 1, available, seen)
        )
        if piece is None:
            more = True
            break

        pieces.append(piece)
        used += separator + len(piece)

    if more:
        pieces.append(_MORE)
        comma = ''

    return f'{opening}{", ".join(pieces)}{comma}{closing}'


def _entries(value: typing.Any, kind: type) -> tuple[int, list[typing.Any]]:
    """Return the length of a container and its first items, at most eight.

    The methods of the builtin class read the stored items, so an overridden
    ``__len__``, ``__getitem__`` or ``items`` plays no part. A dict gives
    its key and value pairs.
    """
    if kind is dict:
        pairs: list[tuple[object, object]] = []
        for pair in _DICT_ITEMS(value):
            if len(pairs) == _ITEMS:
                break
            pairs.append(pair)
        return _DICT_LEN(value), pairs

    length: typing.Callable[[typing.Any], int] = (
        _LIST_LEN if kind is list else _TUPLE_LEN
    )
    item: typing.Callable[[typing.Any, int], object] = (
        _LIST_ITEM if kind is list else _TUPLE_ITEM
    )
    count: int = length(value)
    return count, [item(value, index) for index in range(min(count, _ITEMS))]


def _pair(
    pair: tuple[object, object],
    depth: int,
    room: int,
    seen: dict[int, object],
) -> str | None:
    """Label a key and its value as ``key: value``, or ``None`` if too long."""
    key: str | None = _within(pair[0], depth, room - len(': ') - 1, seen)
    if key is None:
        return None

    value: str | None = _within(
        pair[1], depth, room - len(key) - len(': '), seen
    )
    if value is None:
        return None

    return f'{key}: {value}'


def _within(
    value: object, depth: int, room: int, seen: dict[int, object]
) -> str | None:
    """Label an item of a container in at most ``room`` characters.

    ``None`` means that the item does not fit. Text and ints that cannot fit
    are not written at all, so a long item costs nothing.
    """
    mro: tuple[type, ...] = _MRO.__get__(type(value))
    brackets: tuple[type, str, str] | None = _brackets(mro)
    if brackets is not None:
        if room < _SHORTEST:
            return None
        return _container(value, brackets, depth, room, seen)

    if _surely_longer(value, mro, room):
        return None

    text: str
    try:
        text = _scalar(value, mro, room)
    except _NoRoomError:
        return None

    return text if len(text) <= room else None


def _surely_longer(
    value: typing.Any, mro: tuple[type, ...], room: int
) -> bool:
    """Tell, without writing it, that a value needs more room.

    No label is shorter than one character. The ``repr`` of text has its
    quotes around it, and an int of ``n`` bits has at least
    ``(n - 1) * log10(2) + 1`` digits. A Fraction is measured by its two
    parts and a Decimal by its digits, so a value that is cut costs no work
    in proportion to its size (review R9-ERROR-02).
    """
    if room < 1:
        return True
    if _has(mro, str):
        return str.__len__(value) + len("''") > room
    if _has(mro, bytes):
        return bytes.__len__(value) + len("b''") > room
    if _has(mro, bytearray):
        # ``bytearray.__repr__`` writes the name of a subclass in place of
        # ``bytearray``, so that name is measured too (review CVF-R10-03).
        # Of the builtin types written with their own ``repr``, only
        # ``bytearray`` writes the name of a subclass.
        return (
            bytearray.__len__(value) + len("(b'')") + _name_length(value)
            > room
        )
    if _has(mro, int):
        return (int.bit_length(value) - 1) * 0.30102 >= room

    return _least_length(value, mro, room) > room


def _least_length(value: typing.Any, mro: tuple[type, ...], room: int) -> int:
    """Return how long the label of a Fraction or a Decimal is at least.

    Anything else, and a value whose parts cannot be measured, gives 0, and
    its label is written and measured instead. ``room`` is what is left of
    the budget, which a Decimal longer than that is not read beyond.
    """
    try:
        fraction_class: type | None = fraction_class_of(mro)
        if fraction_class is not None:
            slots: typing.Any = _NAMESPACE.__get__(fraction_class)
            return (
                _name_length(value)
                + len('(, )')
                + _least_digits(slots['_numerator'].__get__(value))
                + _least_digits(slots['_denominator'].__get__(value))
            )

        decimal_class: type | None = _loaded('decimal', 'Decimal')
        if decimal_class is not None and _has(mro, decimal_class):
            return len("Decimal('')") + _decimal_digits(
                value, decimal_class, room
            )
    except Exception:
        return 0

    return 0


def _least_digits(number: int) -> int:
    """Return how many digits an int has at least, from its bits."""
    bits: int = int.bit_length(number)
    return int((bits - 1) * 0.30102) + 1 if bits else 1


def _decimal_digits(value: typing.Any, decimal_class: type, room: int) -> int:
    """Return how many digits a Decimal has at least, without writing it.

    The C ``decimal`` allocates its digits in words, exactly once they need
    more than ``_LEAST_WORDS``, so the size of the value counts them. The
    pure Python ``decimal`` keeps them as text, read from its slot of an
    exact ``Decimal``. A subclass there is labelled by its type, and so is
    a value whose sign, exponent or special flag cannot be written, which
    is told first. Other text that is longer than ``room`` or than the int
    string limit is measured by its length alone, so it is never scanned
    (review CVF-FINAL-02, CVF-R20-04 and CVF-R21-05).
    """
    sizer: typing.Any = _c_method(decimal_class, _C_DECIMAL, '__sizeof__')
    if sizer is None:
        if type(value) is not decimal_class:
            return 0
        # The fields of a fixed size come first: when they give the label
        # of the type, that label is what is measured (review CVF-R21-05).
        slots: _DecimalFields | None = _decimal_slots(value, decimal_class)
        if slots is None:
            return 0
        # Digits that are longer than the room, or beyond the int string
        # limit and so never written, do not fit: their length alone tells,
        # without reading them, also when the limit is off.
        digits: str = slots[1]
        if str.__len__(digits) > room or not _within_int_digits(digits):
            return str.__len__(digits)

        return str.__len__(digits) if _plain_digits(digits) else 0

    size: int = sizer(value)
    # ``object.__sizeof__`` gives the size without the allocated words.
    words: int = (size - object.__sizeof__(value)) // _WORD[0]
    if words <= _LEAST_WORDS:
        return 0

    return _WORD[1] * (words - 1) + 1


def _scalar(
    value: typing.Any, mro: tuple[type, ...], room: int = _UNBOUNDED
) -> str:
    """Label a value that is no container.

    A recipe that raises gives the label of the type instead. Inside a
    container ``room`` is what is left of the budget: a class name, a zone
    name or another fragment that is longer raises ``_NoRoomError`` before
    it is written (review R9-ERROR-05).
    """
    try:
        label: str | None = _builtin(value, mro)
        if label is None:
            label = _library(value, mro, room)
    except _NoRoomError:
        raise
    except Exception:
        return _type_label_within(value, room)

    if label is None:
        return _type_label_within(value, room)

    return label


def _builtin(value: typing.Any, mro: tuple[type, ...]) -> str | None:
    """Label a value of a builtin scalar type, or return ``None``."""
    if value is None:
        return 'None'
    if _has(mro, bool):
        return bool.__repr__(value)
    if _has(mro, int):
        try:
            return int.__repr__(value)
        except ValueError:
            # More digits than ``sys.get_int_max_str_digits()`` allows.
            return f'<int of {int.bit_length(value)} bits>'

    writer: typing.Any
    for kind, writer in (
        (float, float.__repr__),
        (complex, complex.__repr__),
        (str, str.__repr__),
        (bytes, bytes.__repr__),
        (bytearray, bytearray.__repr__),
    ):
        if _has(mro, kind):
            return str.__str__(writer(value))

    return None


def _library(
    value: typing.Any, mro: tuple[type, ...], room: int
) -> str | None:
    """Label a number or a datetime of the standard library, or ``None``."""
    decimal_class: type | None = _loaded('decimal', 'Decimal')
    if decimal_class is not None and _has(mro, decimal_class):
        return f"Decimal('{_decimal_text(value, decimal_class)}')"

    fraction_class: type | None = fraction_class_of(mro)
    if fraction_class is not None:
        _fit(_name_length(value) + len('(, )'), room)
        parts: tuple[str, str] | None = _fraction_parts(value, fraction_class)
        if parts is None:
            return _too_many_digits(value)

        return f'{type_name(value)}({parts[0]}, {parts[1]})'

    classes: dict[str, type] | None = _loaded_classes(
        'datetime', _DATETIME_CLASSES
    )
    if classes is None:
        return None

    return _datetime(value, mro, classes, room)


def _decimal_text(value: typing.Any, decimal_class: type) -> str:
    """Write a ``Decimal`` as ``str`` writes it.

    The ``Decimal.__str__`` of the C module reads the stored digits. The
    one of the pure Python module reads them through attribute lookup on
    the value, which a subclass can intercept, and asks the current
    context for the letter of the exponent. So there the text is formatted
    from the four stored fields of an exact ``Decimal`` instead, and any
    other value raises ``TypeError`` and gets the label of its type
    (HOST-R13-CLASSES A).
    """
    writer: typing.Any = _c_method(decimal_class, _C_DECIMAL, '__str__')
    if writer is not None:
        return str.__str__(writer(value))

    fields: _DecimalFields | None = _decimal_fields(value, decimal_class)
    if fields is None:
        raise TypeError('a pure Python Decimal that cannot be written')

    return _decimal_fields_text(fields)


#: The sign, digits, exponent and special flag of a pure Python Decimal.
_DecimalFields: typing.TypeAlias = tuple[int, str, 'int | str', bool]

#: The largest exponent of a Decimal that a label writes.
_EXPONENT_LIMIT: int = 999_999

#: The exponents of the special values of the pure Python ``decimal``.
_SPECIAL_EXPONENTS: tuple[str, ...] = ('F', 'n', 'N')


#: The module and the name of the ``Decimal`` written in C.
_C_DECIMAL: tuple[str, str] = ('_decimal', 'Decimal')
#: The module and the name of the ``timezone`` written in C.
_C_TIMEZONE: tuple[str, str] = ('_datetime', 'timezone')


def _c_method(cls: type, c_class: tuple[str, str], name: str) -> typing.Any:
    """Return the method ``name`` of the C class ``cls``, or ``None``.

    Two things have to hold together. ``cls`` is, by identity, the class
    ``c_class`` names in its C module, read as ``_loaded`` reads it, so a
    class written in C that was put in the public module, such as
    ``BaseException``, whose ``__str__`` calls the ``__str__`` of its
    arguments, does not qualify (review CVF-R22-01). And the method is a
    slot wrapper or a method descriptor in the namespace of ``cls`` whose
    ``__objclass__`` is ``cls`` itself, which only C code makes, so a
    class of Python put in both modules, holding a method taken from
    another class such as ``object.__str__``, does not qualify either
    (review CVF-R20-01 and CVF-R21-01). Such a method checks in C that the
    value is an instance of the class before it reads the stored fields.
    PyPy has no such C module and writes the methods of its built-in
    classes as functions, so there nothing qualifies and the pure Python
    classes are read through their slots. The namespace is read as
    ``_class_entry`` reads it.
    """
    if cls is not _loaded(*c_class):
        return None

    method: object = _class_entry(cls, name)
    kind: type = type(method)
    if (
        any(kind is trusted for trusted in _C_METHOD_TYPES)
        and typing.cast(_CMethod, method).__objclass__ is cls
    ):
        return method

    return None


def _decimal_fields(
    value: typing.Any, decimal_class: type
) -> _DecimalFields | None:
    """Return the four fields of a pure Python Decimal that can be written.

    Its slots can be written, so only an exact ``Decimal`` whose stored
    fields are plain builtins qualifies (review CVF-R11-03), with a sign
    of 0 or 1, ASCII digits and an exponent of at most six digits, or one
    of the three exponent letters of a special value (HOST-R13-CLASSES A).
    The digits must be within the int string limit, which their length
    tells before they are read (review CVF-FINAL-02). The fields are read
    only through slots (review PR85-R15-LABEL-CLASS-TRUST). Anything else
    gives ``None``.
    """
    fields: _DecimalFields | None = _decimal_slots(value, decimal_class)
    if (
        fields is None
        or not _within_int_digits(fields[1])
        or not _plain_digits(fields[1])
    ):
        return None

    return fields


def _decimal_slots(
    value: typing.Any, decimal_class: type
) -> _DecimalFields | None:
    """Return the fields of a pure Python Decimal, all but its digits checked.

    The sign, the exponent and the special flag have a size of their own,
    and of the digits only the type is checked, so nothing here reads more
    than a few characters (review CVF-R21-05). Anything else gives
    ``None``.
    """
    if type(value) is not decimal_class:
        return None

    try:
        sign: object = _field_reader(decimal_class, '_sign').__get__(value)
        digits: object = _field_reader(decimal_class, '_int').__get__(value)
        exponent: object = _field_reader(decimal_class, '_exp').__get__(value)
        special: object = _field_reader(decimal_class, '_is_special').__get__(
            value
        )
    except (AttributeError, TypeError):
        # A slot that was never set, or a field that is no slot.
        return None

    if (
        type(sign) is not int
        or type(digits) is not str
        or type(special) is not bool
        or not (sign == 0 or sign == 1)
    ):
        return None

    if special:
        if type(exponent) is not str or exponent not in _SPECIAL_EXPONENTS:
            return None
    elif (
        type(exponent) is not int
        or not digits
        or not -_EXPONENT_LIMIT <= exponent <= _EXPONENT_LIMIT
    ):
        return None

    return sign, digits, exponent, special


def _plain_digits(digits: str) -> bool:
    """Tell whether stored digits are ASCII digits, or none at all."""
    return str.isascii(digits) and (str.isdecimal(digits) or not digits)


def _within_int_digits(digits: str) -> bool:
    """Tell whether text of digits is within the int string limit, if any."""
    limit: typing.Any = getattr(sys, 'get_int_max_str_digits', None)
    return limit is None or not limit() or str.__len__(digits) <= limit()


def _decimal_fields_text(fields: _DecimalFields) -> str:
    """Format the fields of a Decimal as its ``__str__`` does.

    This is the scientific form of ``Decimal.__str__`` with the capital
    ``E`` of the default context.
    """
    sign_number, digits, exponent, special = fields
    sign: str = '-' if sign_number else ''
    if special:
        if exponent == 'F':
            return f'{sign}Infinity'
        return f'{sign}{"NaN" if exponent == "n" else "sNaN"}{digits}'

    power: int = typing.cast(int, exponent)
    count: int = str.__len__(digits)
    leftdigits: int = power + count
    dotplace: int = leftdigits if power <= 0 and leftdigits > -6 else 1
    text: str
    if dotplace <= 0:
        text = '0.' + '0' * -dotplace + digits
    elif dotplace >= count:
        text = digits + '0' * (dotplace - count)
    else:
        text = digits[:dotplace] + '.' + digits[dotplace:]
    if leftdigits != dotplace:
        text += f'E{leftdigits - dotplace:+d}'
    return sign + text


def _fraction_parts(
    value: typing.Any, fraction_class: type
) -> tuple[str, str] | None:
    """Write the numerator and the denominator of a ``Fraction``.

    They are read from the slots of ``Fraction`` itself and written with
    ``int.__repr__``, which raises ``TypeError`` for anything but an int.
    ``None`` means a part with more digits than
    ``sys.get_int_max_str_digits()`` allows.
    """
    slots: typing.Any = _NAMESPACE.__get__(fraction_class)
    try:
        return (
            int.__repr__(slots['_numerator'].__get__(value)),
            int.__repr__(slots['_denominator'].__get__(value)),
        )
    except ValueError:
        return None


def _too_many_digits(value: object) -> str:
    """Return the label of a Fraction with a part CPython cannot write.

    The wording is the one 4.2.2 gave such a value.
    """
    return f'<{type_name(value)} with too many digits to show>'


#: The classes of ``datetime`` that a label reads, all from the namespace
#: of the module (review CVF-R21-02).
_DATETIME_CLASSES: frozenset[str] = frozenset(
    ('datetime', 'date', 'time', 'timedelta', 'timezone')
)


def _datetime(
    value: typing.Any,
    mro: tuple[type, ...],
    classes: dict[str, type],
    room: int,
) -> str | None:
    """Label a date, time, datetime or timedelta, or return ``None``."""
    fields: tuple[str, ...]
    for name, fields in (
        ('datetime', _DATETIME_FIELDS),
        ('date', _DATE_FIELDS),
        ('time', _TIME_FIELDS),
        ('timedelta', _DELTA_FIELDS),
    ):
        kind: type = classes[name]
        if _has(mro, kind):
            stored: list[typing.Any] = _fields(value, kind, fields, classes)
            prefix: str = f'datetime.{name}'
            if type(value) is not kind:
                _fit(_name_length(value), room)
                prefix = type_name(value)
            return _DATETIME_WRITERS[name](prefix, stored, classes, room)

    return None


def _reads_stored_fields(classes: dict[str, type]) -> bool:
    """Tell whether the fields of the datetime classes are C descriptors.

    The C module of CPython reads the stored fields. The pure Python module
    of PyPy has properties that read attributes of the value, and keeps
    the fields in slots of the same name with a leading underscore. The
    type of the descriptor is compared by identity, so neither its name
    nor anything else of a class the caller put in the module is asked
    (review PR85-R15-LABEL-CLASS-TRUST).
    """
    return _reads_stored(_class_entry(classes['date'], 'year'))


def _fields(
    value: typing.Any,
    kind: type,
    fields: tuple[str, ...],
    classes: dict[str, type],
) -> list[typing.Any]:
    """Read the fields of a datetime value without its own lookup.

    Each field is found in the namespaces of the classes of ``kind``, the
    class of the module, never of the value, so an override in a subclass
    plays no part. A C getter or a slot reads it. The pure Python module
    has properties instead, which a subclass can intercept, so there only
    the exact class is read, from the slots that the properties read, and
    a subclass raises ``TypeError``, which labels it by its type. Anything
    else, such as a property of a class that the caller put in the module
    in place of the library class, is never called and raises
    ``TypeError`` as well (review PR85-R15-LABEL-CLASS-TRUST).
    """
    namespaces: list[typing.Any] = [
        _NAMESPACE.__get__(base) for base in _MRO.__get__(kind)
    ]
    if not all(exact_names(namespace) for namespace in namespaces):
        raise TypeError('a namespace with a key that is no str')

    stored: list[typing.Any] = []
    for field in fields:
        reader: object = _found(namespaces, field)
        if not _reads_stored(reader):
            if type(value) is not kind:
                raise TypeError('a subclass of the pure Python datetime')
            reader = _found(namespaces, f'_{field}')
            if type(reader) is not types.MemberDescriptorType:
                raise TypeError(f'no stored field {field}')
        stored.append(typing.cast(typing.Any, reader).__get__(value))

    return stored


def _found(namespaces: list[typing.Any], name: str) -> object:
    """Return the first entry ``name`` of the namespaces, or ``None``.

    The namespaces hold exact ``str`` keys only, so a lookup compares
    nothing of the caller.
    """
    for namespace in namespaces:
        if name in namespace:
            return namespace[name]

    return None


def _reads_stored(entry: object) -> bool:
    """Tell whether a namespace entry is a C getter or a slot."""
    return (
        type(entry) is types.GetSetDescriptorType
        or type(entry) is types.MemberDescriptorType
    )


def _numbers(fields: list[typing.Any]) -> list[str]:
    """Write ints with ``int.__repr__``, which raises for anything else."""
    return [int.__repr__(field) for field in fields]


def _clock(numbers: list[str]) -> list[str]:
    """Drop a zero microsecond, and then a zero second, as ``repr`` does."""
    hour, minute, second, microsecond = numbers
    if microsecond != '0':
        return [hour, minute, second, microsecond]
    if second != '0':
        return [hour, minute, second]
    return [hour, minute]


def _keywords(
    tzinfo: object, fold: str, classes: dict[str, type], room: int
) -> str:
    """Write the ``fold`` and ``tzinfo`` keywords in the order of ``repr``.

    The C module writes ``fold`` first, the pure Python module ``tzinfo``.
    """
    words: list[str] = []
    if fold != '0':
        words.append(f'fold={fold}')
    if tzinfo is not None:
        zone: str = f'tzinfo={_tzinfo(tzinfo, classes, room)}'
        if _reads_stored_fields(classes):
            words.append(zone)
        else:
            words.insert(0, zone)

    return ''.join(f', {word}' for word in words)


def _tzinfo(tzinfo: object, classes: dict[str, type], room: int) -> str:
    """Label a ``tzinfo`` without asking it anything.

    ``datetime.timezone.utc`` and other exact ``datetime.timezone`` objects
    are written from the offset and the name they were made with, as their
    ``repr`` does, without calling it: on PyPy that ``repr`` writes the name
    and the offset with their own ``repr``. Any other ``tzinfo`` is
    labelled by its type. A name or a class name longer than ``room`` is
    not written. The class is read from the module, so only its namespace
    is asked, never its attributes (review PR85-R15-LABEL-CLASS-TRUST).
    """
    zone: typing.Any = classes['timezone']
    if tzinfo is _class_entry(zone, 'utc'):
        return 'datetime.timezone.utc'
    if type(tzinfo) is not zone:
        return _type_label_within(tzinfo, room)

    arguments: tuple[typing.Any, ...] = _made_with(tzinfo, zone)
    offset: typing.Any = arguments[0]
    written: list[str] = [
        _scalar(offset, _MRO.__get__(type(offset)), room)
        if type(offset) is classes['timedelta']
        else _type_label_within(offset, room)
    ]
    if len(arguments) > 1:
        # The name of a ``timezone`` is always text, of any subclass, and
        # its ``repr`` is at least two characters longer. The copy keeps a
        # ``__len__`` of a subclass out on PyPy.
        name: str = arguments[1]
        _fit(str.__len__(name) + len("''"), room)
        written.append(str.__repr__(str.__add__(name, '')))

    return f'datetime.timezone({", ".join(written)})'


def _made_with(tzinfo: object, zone: type) -> tuple[typing.Any, ...]:
    """Return the offset of a timezone, and its name if it was given one.

    The ``timezone`` written in C tells them with its own method
    ``__getinitargs__`` (``_c_method``). The pure Python one
    keeps them in slots, and a name of ``None`` means none was given.
    Anything else, such as a method of a class the caller put in the
    module, raises ``TypeError``: the type of a method tells nothing of
    where it comes from, and a method of ``object`` that a class takes
    over can call code of the class (review CVF-R20-01).
    """
    made_with: object = _c_method(zone, _C_TIMEZONE, '__getinitargs__')
    if made_with is not None:
        return typing.cast(_ArgumentsReader, made_with)(tzinfo)

    offset: object = _field_reader(zone, '_offset').__get__(tzinfo)
    name: object = _field_reader(zone, '_name').__get__(tzinfo)
    return (offset,) if name is None else (offset, name)


def _write_date(
    prefix: str, stored: list[typing.Any], classes: dict[str, type], room: int
) -> str:
    """Write a date as its ``repr`` does."""
    return f'{prefix}({", ".join(_numbers(stored))})'


def _write_datetime(
    prefix: str, stored: list[typing.Any], classes: dict[str, type], room: int
) -> str:
    """Write a datetime as its ``repr`` does.

    The fold is written with ``int.__repr__``, never tested for truth: the
    pure Python ``datetime`` of PyPy keeps an int subclass as it was given,
    with its own ``__bool__``.
    """
    numbers: list[str] = _numbers(stored[:7])
    written: list[str] = numbers[:3] + _clock(numbers[3:])
    keywords: str = _keywords(
        stored[7], int.__repr__(stored[8]), classes, room
    )
    return f'{prefix}({", ".join(written)}{keywords})'


def _write_time(
    prefix: str, stored: list[typing.Any], classes: dict[str, type], room: int
) -> str:
    """Write a time as its ``repr`` does, with the fold as a datetime."""
    written: list[str] = _clock(_numbers(stored[:4]))
    keywords: str = _keywords(
        stored[4], int.__repr__(stored[5]), classes, room
    )
    return f'{prefix}({", ".join(written)}{keywords})'


def _write_timedelta(
    prefix: str, stored: list[typing.Any], classes: dict[str, type], room: int
) -> str:
    """Write a timedelta as its ``repr`` does, ``0`` for a zero one."""
    words: list[str] = [
        f'{word}={number}'
        for word, number in zip(
            ('days', 'seconds', 'microseconds'), _numbers(stored), strict=True
        )
        if number != '0'
    ]
    return f'{prefix}({", ".join(words) or "0"})'


#: The writer of every datetime class, by its name in ``datetime``.
_DATETIME_WRITERS: dict[
    str,
    typing.Callable[[str, list[typing.Any], dict[str, type], int], str],
] = {
    'date': _write_date,
    'datetime': _write_datetime,
    'time': _write_time,
    'timedelta': _write_timedelta,
}
