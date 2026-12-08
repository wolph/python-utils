"""
This module provides custom container classes with enhanced functionality.

Classes::

    CastedDictBase: Abstract base class for dictionaries that cast keys and
        values.
    CastedDict: Dictionary that casts keys and values to specified types.
    LazyCastedDict: Dictionary that lazily casts values to specified types upon
        access.
    UniqueList: List that only allows unique values, with configurable behavior
        on duplicates.
    SliceableDeque: Deque that supports slicing and enhanced equality checks.

Type Aliases::

    KT: Type variable for dictionary keys.
    VT: Type variable for dictionary values.
    DT: Type alias for a dictionary with keys of type KT and values of type VT.
    KT_cast: Type alias for a callable that casts dictionary keys.
    VT_cast: Type alias for a callable that casts dictionary values.
    HT: Type variable for hashable values in UniqueList.
    T: Type variable for generic types.
    DictUpdateArgs: Union type for arguments that can be used to update a
        dictionary.
    OnDuplicate: Literal type for handling duplicate values in UniqueList.

Usage::

    - CastedDict and LazyCastedDict can be used to create dictionaries with
        automatic type casting.
    - UniqueList ensures all elements are unique and can raise an error on
        duplicates.
    - SliceableDeque extends deque with slicing support and enhanced equality
        checks.

Examples:
    >>> d = CastedDict(int, int)
    >>> d[1] = 2
    >>> d['3'] = '4'
    >>> d.update({'5': '6'})
    >>> d.update([('7', '8')])
    >>> d
    {1: 2, 3: 4, 5: 6, 7: 8}

    >>> l = UniqueList(1, 2, 3)
    >>> l.append(4)
    >>> l.append(4)
    >>> l.insert(0, 4)
    >>> l.insert(0, 5)
    >>> l[1] = 10
    >>> l
    [5, 10, 2, 3, 4]

    >>> d = SliceableDeque([1, 2, 3, 4, 5])
    >>> d[1:4]
    SliceableDeque([2, 3, 4])
"""

# pyright: reportIncompatibleMethodOverride=false
import abc
import collections
import collections.abc
import contextlib
import contextvars
import functools
import itertools
import operator
import sys
import types
import typing
import weakref

if typing.TYPE_CHECKING:
    import _typeshed  # noqa: F401
    import typing_extensions

#: A type alias for a type that can be used as a key in a dictionary.
KT = typing.TypeVar('KT')
#: A type alias for a type that can be used as a value in a dictionary.
VT = typing.TypeVar('VT')
GD = typing.TypeVar('GD')
#: The key and value types of the other operand of a dictionary union.
_T1 = typing.TypeVar('_T1')
_T2 = typing.TypeVar('_T2')
#: Marks a key that a ``LazyCastedDict`` did not find, or that its key cast
#: rejected.
_MISSING: typing.Final[object] = object()
#: The `__contains__` of `dict` itself, for a `LazyCastedDict` without a
#: subclass.
_DICT_CONTAINS: typing.Any = vars(dict)['__contains__']
#: The `__getitem__` of `dict` itself, for a `LazyCastedDict` without a
#: subclass.
_DICT_GETITEM: typing.Any = vars(dict)['__getitem__']
#: More methods of `dict` itself, for the fast paths of the exact classes
#: `CastedDict` and `LazyCastedDict`.
_DICT_GET: typing.Any = vars(dict)['get']
_DICT_EQ: typing.Any = vars(dict)['__eq__']
_DICT_ITEMS: typing.Any = vars(dict)['items']
_DICT_VALUES: typing.Any = vars(dict)['values']
_DICT_COPY: typing.Any = vars(dict)['copy']
_DICT_UPDATE: typing.Any = vars(dict)['update']
_DICT_NEW: typing.Any = dict.__new__
_DICT_POP: typing.Any = vars(dict)['pop']
_DICT_SETDEFAULT: typing.Any = vars(dict)['setdefault']


#: The keywords that `list.sort` takes, see `UniqueList.sort`.
_SORT_KEYWORDS: frozenset[str] = frozenset(('key', 'reverse'))


def _list_sort_signature(
    self: list[typing.Any],
    /,
    *,
    key: collections.abc.Callable[[typing.Any], typing.Any] | None = None,
    reverse: bool = False,
) -> None:
    """
    Shows the signature of `list.sort` for `UniqueList.sort`.

    Never called: `UniqueList.sort` takes any arguments, so that it can
    hand them to a list base as they are, and `inspect.signature` follows
    its `__wrapped__` to this function.

    Args:
        self (list[typing.Any]): The list.
        key (Callable[[typing.Any], typing.Any] | None, optional): Returns
            the value to compare an item by. Defaults to the item itself.
        reverse (bool, optional): Sort in descending order. Defaults to
            False.
    """


#: A type alias for a dictionary with keys of type KT and values of type VT.
DT = dict[KT, VT]
#: A type alias for the casted type of a dictionary key.
KT_cast = collections.abc.Callable[..., KT] | None
#: A type alias for the casted type of a dictionary value.
VT_cast = collections.abc.Callable[..., VT] | None
#: A type alias for the hashable values of the `UniqueList`
HT = typing.TypeVar('HT', bound=collections.abc.Hashable)
#: A type alias for a regular generic type
T = typing.TypeVar('T')

#: Argument shapes accepted when updating a casted dict: a mapping, an iterable
#: of key/value pairs, or a keys-and-getitem object.
# Kept as `typing.Union` (not PEP 604 `|`): one member is a string forward
# reference, and `|` evaluates its operands eagerly, raising `TypeError` on a
# `str` operand at runtime. `typing.Union` accepts it as a lazy `ForwardRef`.
DictUpdateArgs = typing.Union[
    collections.abc.Mapping[KT, VT],
    collections.abc.Iterable[tuple[KT, VT]],
    '_typeshed.SupportsKeysAndGetItem[KT, VT]',
]

#: Policy for ``UniqueList`` duplicates: silently ``'ignore'`` or ``'raise'``.
OnDuplicate = typing.Literal['ignore', 'raise']
#: The two policies, as the literals that `_checked_on_duplicate` returns.
_IGNORE: OnDuplicate = 'ignore'
_RAISE: OnDuplicate = 'raise'

#: Marks the state that ``CastedDictBase.__reduce_ex__`` writes, to tell it
#: apart from the default state of an instance with slots.
_CASTED_DICT_STATE: str = 'python_utils.containers.CastedDictBase'
#: Marks the state that ``UniqueList.__reduce_ex__`` writes, with the items.
_UNIQUE_LIST_STATE: str = 'python_utils.containers.UniqueList'


# The label of a caller's value in an error message of this module. Building
# that text runs no code of the caller: a `__repr__`, a `__str__`, a
# `__getattribute__`, a property of a metaclass or a method of a `tzinfo` can
# raise, block or change state, and its error would replace the one that is
# reported. The label is built per type from the stored state, read with the
# builtin methods of the type and the descriptors of the class that defines
# them, never through an attribute lookup on the value:
#
# - `None`, `bool`, `int`, `float`, `complex`, `str`, `bytes` and
#   `bytearray`, subclasses included, through the method of the builtin type,
#   such as `int.__repr__(value)`. An int with more digits than
#   `sys.get_int_max_str_digits()` allows is described by its size.
# - `decimal.Decimal` through `Decimal.__str__` as `Decimal('...')`. Where
#   that method is written in Python, as on PyPy, it is not called, and only
#   an instance of `Decimal` itself is shown that way, written from its four
#   stored fields as that method writes them, when each is of its exact
#   builtin type and the exponent has at most six digits.
# - `fractions.Fraction` from its stored numerator and denominator. It is
#   told by the slots of a class of that name in a `fractions` module, so a
#   `Fraction` of any load of the module counts, see `_fraction_class`.
# - `datetime.date`, `time`, `datetime` and `timedelta` from their fields,
#   read through the descriptors of the builtin classes and written as the
#   builtin `repr` writes them. Where those descriptors are properties
#   written in Python, as on PyPy, only an instance of the builtin class
#   itself is shown that way. An attached `tzinfo` is never asked anything:
#   it is shown by its type, except `datetime.timezone.utc` and the other
#   `datetime.timezone` instances, written from their stored offset and name.
# - A class as `<class 'module.name'>`.
# - A list, tuple, dict, set or frozenset, subclasses included, item by item
#   with these rules, under one budget: two levels deep, eight items per
#   container and 200 characters in total. A container that is already being
#   shown, or was shown once before, is `[...]`, `(...)` or `{...}`.
# - Anything else, and any of the above whose rule fails, as
#   `<QualifiedName object>`, with the qualified name of its type read through
#   the descriptor of `type`, and `<object>` when even that fails.
#
# No module is imported to show a value: a class of a module that was never
# loaded has no instances to show. The rules are the ones of the helpers of
# the other modules of this package, which are folded into one after 5.0.

#: The most levels of containers that a label opens.
_LABEL_DEPTH: int = 2
#: The most items of one container that a label shows before `...`.
_LABEL_ITEMS: int = 8
#: The most characters of a label.
_LABEL_LENGTH: int = 200
#: The characters kept free for the closing brackets and the `...` marks of
#: the containers that are open when the text is cut.
_LABEL_RESERVE: int = 20
#: What stands for the rest of a container or a text that is left out.
_LABEL_MORE: str = '...'
#: The start of a text that a label can show, see `_Labeller.scalar`.
_LABEL_PREFIX: slice = slice(0, _LABEL_LENGTH)
#: The descriptors of `type` that read a class without its metaclass.
_TYPE_NAME: typing.Any = type.__dict__['__name__']
_TYPE_QUALNAME: typing.Any = type.__dict__['__qualname__']
_TYPE_MODULE: typing.Any = type.__dict__['__module__']
_TYPE_FLAGS: typing.Any = type.__dict__['__flags__']
#: `Py_TPFLAGS_HEAPTYPE`: a class made at run time, whose `__module__` is an
#: entry of its namespace. CPython and PyPy set it alike.
_HEAP_TYPE: int = 1 << 9


def _is_subclass(kind: type, base: type | None) -> bool:
    """
    Returns whether `kind` is `base` or a subclass of it.

    `type.__subclasscheck__` walks the method resolution order of `kind` and
    asks no `__subclasscheck__` of a metaclass, such as the one of
    `abc.ABCMeta` that `fractions.Fraction` has.
    """
    return base is not None and type.__subclasscheck__(base, kind)


def _is_text(value: object) -> 'typing_extensions.TypeIs[str]':
    """
    Tells whether a value is a `str`, by its type and the bases of it.

    `isinstance` reads a `__class__` attribute of the value when its type
    is not a subclass, which can run code of the caller.
    """
    return _is_subclass(type(value), str)


def _is_integer(value: object) -> 'typing_extensions.TypeIs[int]':
    """Tells whether a value is an `int`, as `_is_text` does for `str`."""
    return _is_subclass(type(value), int)


def _loaded_class(module_name: str, class_name: str) -> type | None:
    """
    Returns a class of a standard module that is loaded already, or None.

    No module is imported, which could run an import hook. A program can
    put any object in `sys.modules` and any class in the module, so only an
    exact module is read, through its namespace, whose keys are compared
    one by one as exact `str`: `getattr` would run a `__getattribute__` or
    `__getattr__` of the program, and a lookup the `__eq__` of a key of a
    `str` subclass. The class is not trusted for what it is called: a
    label reads its values only through a getter of C or a slot, and calls
    a method only of the classes of the C modules `_decimal` and
    `_datetime`, told by identity, see `_field_reader`
    (CONT-R20-LABEL-CLASS-TRUST). This is the rule of `_messages.py`.
    """
    module: object = sys.modules.get(module_name)
    if type(module) is not types.ModuleType:
        return None

    namespace: dict[object, object] = types.ModuleType.__getattribute__(
        module, '__dict__'
    )
    key: object
    found: object
    for key, found in namespace.items():
        if type(key) is str and str.__eq__(key, class_name):
            # By its type, as `isinstance` would read a `__class__`
            # attribute of an object that a program put in the place of
            # the class.
            if _is_subclass(type(found), type):
                return typing.cast(type, found)
            return None

    return None


def _class_entry(klass: type, name: str) -> object:
    """
    Returns the entry `name` of the namespace of a class, or None.

    The class is one that `_loaded_class` found, which a program can put in
    the module, so its namespace is asked only when every key is an exact
    `str`, see `_exact_names`, and None is returned otherwise.
    """
    namespace: types.MappingProxyType[str, object] = _class_namespace(klass)
    if not _exact_names(namespace):
        return None

    return namespace.get(name)


def _reads_stored(entry: object) -> bool:
    """
    Tells whether a namespace entry reads a stored field without code.

    A slot reads the object it stores and nothing else. A getter of C runs
    whatever its type does, as the getter `__isabstractmethod__` of
    `property` asks the getter function of the value for an attribute
    (CONT-R21-LABEL-PROVENANCE), so a getter counts only when the class it
    belongs to is a class of the C module `_datetime`, told by identity.
    The types are compared by identity, so nothing of the entry is asked
    but the class of a getter, which its exact type stores.
    """
    if type(entry) is types.MemberDescriptorType:
        return True
    if type(entry) is not types.GetSetDescriptorType:
        return False

    owner: object = typing.cast(typing.Any, entry).__objclass__
    return any(
        owner is _loaded_class('_datetime', name) for name in _DATETIME_CLASSES
    )


def _field_reader(klass: type, name: str) -> typing.Any:
    """
    Returns the descriptor of a class that reads a stored field.

    A property or a method of a class that a program put in the module in
    place of the class of the standard library would run the code of the
    program (CONT-R20-LABEL-CLASS-TRUST), so anything but a getter of C or
    a slot raises `TypeError`, which labels the value by its type.
    """
    entry: object = _class_entry(klass, name)
    if not _reads_stored(entry):
        raise TypeError(f'no stored field {name}')

    return entry


#: Every position of a sequence, see `_plain_text`.
_WHOLE: slice = slice(None)


def _plain_text(value: str) -> str:
    """
    Returns the characters of a `str`, or of a subclass, as a plain `str`.

    `str.__getitem__` reads the stored characters on CPython and PyPy
    alike. `str.__str__` calls the `__len__` of a subclass on PyPy, which
    can raise or answer otherwise.

    Args:
        value (str): The text, of `str` or of a subclass.

    Returns:
        str: The same characters, as a `str`.
    """
    plain: str = str.__getitem__(value, _WHOLE)
    return plain


def _cut_text(value: str, room: int) -> str:
    """
    Returns the start of a text that a label with `room` characters left
    can show, as a plain `str`.

    One character more than the room is kept, so that `_Labeller.take`
    still sees that the text is longer and marks the cut. Only that start
    is copied, by `str.__getitem__`, whatever the length of the text.
    """
    start: str = str.__getitem__(value, slice(0, room + 1))
    return start


def _type_text(
    kind: type, descriptor: typing.Any, room: int = _LABEL_LENGTH
) -> str:
    """
    Returns a name of `kind` through a descriptor of `type`, as a str.

    No more of the name than `room` characters is copied, see `_cut_text`.
    """
    return _cut_text(descriptor.__get__(kind), room)


def _type_label(value: object, room: int = _LABEL_LENGTH) -> str:
    """
    Returns the label of a value by its type alone.

    >>> _type_label(5)
    '<int object>'
    """
    try:
        return f'<{_type_text(type(value), _TYPE_QUALNAME, room)} object>'
    except Exception:
        return '<object>'


def _too_many_digits(kind: type, room: int = _LABEL_LENGTH) -> str:
    """
    Returns the label of a number with more digits than a label writes.

    The wording is the one the converters give a number whose digits
    cannot be written, with the name of the type, so that both modules
    label such a number alike, see `_NUMBER_DIGITS`.
    """
    name: str = _type_text(kind, _TYPE_NAME, room)
    return f'<{name} with too many digits to show>'


#: The most bits of an int whose digits a label writes. Every int with more
#: bits has more than 4300 digits, the default limit of
#: `sys.set_int_max_str_digits`, so the label is the same as under that
#: limit when a program has turned it off. Writing the digits takes more
#: than linear time, and a message shows 180 of them at most.
_INT_TEXT_BITS: int = 14285
#: The most digits of a `Decimal` that a label writes, the default limit
#: of `sys.set_int_max_str_digits` again. A `Decimal` with more is shown as
#: having too many digits, see `_decimal_digits`.
_NUMBER_DIGITS: int = 4300
#: The bytes and the decimal digits of one word of the C `decimal`. Its
#: `Decimal.__sizeof__` adds the words it allocated for the digits.
_DECIMAL_WORD: tuple[int, int] = (8, 19) if sys.maxsize > 2**32 else (4, 9)
#: The words that the C `decimal` keeps in the object itself, which can
#: hold fewer digits. Above it the allocation fits the digits.
_DECIMAL_LEAST_WORDS: int = 4


def _int_digits(value: int) -> str | None:
    """Returns the digits of an int, or None when it has too many."""
    if int.bit_length(value) <= _INT_TEXT_BITS:
        try:
            return int.__repr__(value)
        except ValueError:
            pass

    return None


def _int_text(value: int) -> str:
    """Returns the digits of an int, or its size when it has too many."""
    digits: str | None = _int_digits(value)
    if digits is None:
        return f'<int of {int.bit_length(value)} bits>'

    return digits


#: The builtin scalar types and how each writes a value it stores, in the
#: order in which they are tried. `bool` comes before `int`.
_SCALARS: tuple[tuple[type, typing.Any], ...] = (
    (bool, bool.__repr__),
    (int, _int_text),
    (float, float.__repr__),
    (complex, complex.__repr__),
    (str, str.__repr__),
    (bytes, bytes.__repr__),
    (bytearray, bytearray.__repr__),
)
#: The lists whose write was taken back inside a write of several steps,
#: by `id`, with every error that a write raised for it, see
#: `UniqueList._as_one_write`. A write around it is put back only for one
#: of those errors, so a failure that a list base caught leaves a later,
#: other error alone, and a second failure that it caught does not hide
#: the first one when that is raised after all (CONT-R21-ROLLBACK-OVERWRITE).
#: A context variable, so that threads and tasks that write at the same
#: time do not share it.
_UNDONE: contextvars.ContextVar[dict[int, list[BaseException]] | None] = (
    contextvars.ContextVar('python_utils.containers._UNDONE', default=None)
)


def _was_undone(
    undone: dict[int, list[BaseException]], items: object, error: BaseException
) -> bool:
    """
    Tells whether a write of `items` was put back for `error` itself.

    The errors are compared by identity, and they are kept alive in
    `undone`, so no other error can have the `id` of one of them.
    """
    found: list[BaseException] = undone.get(id(items), [])
    return any(error is taken for taken in found)


#: The scalars whose length grows with the value, see `_Labeller.scalar`.
_SEQUENCE_SCALARS: tuple[type, ...] = (str, bytes, bytearray)


def _class_text(value: type, room: int = _LABEL_LENGTH) -> str:
    """
    Returns `<class 'module.name'>` from the stored names of a class.

    No more of either name than `room` characters is copied.
    """
    qualname: str = _type_text(value, _TYPE_QUALNAME, room)
    module: object = _class_module(value)
    if _is_text(module) and not str.__eq__(module, 'builtins'):
        qualname = f'{_cut_text(module, room)}.{qualname}'

    return f"<class '{qualname}'>"


def _class_module(value: type) -> object:
    """
    Returns the `__module__` of a class without comparing a key of it.

    `type.__module__` looks the name up in the namespace of a class made
    at run time, which compares it with each stored key of the same hash,
    and a key of a `str` subclass runs its own `__eq__` there
    (CONT-R20-CLASS-LABEL-COLLISION). Such a namespace is read by
    iteration instead, which compares nothing, and only an exact `str`
    key is compared, with the method of `str`. A class built into the
    interpreter or an extension takes the name from its C type and looks
    nothing up. None when the class has no such entry.
    """
    if not _TYPE_FLAGS.__get__(value) & _HEAP_TYPE:
        builtin: object = _TYPE_MODULE.__get__(value)
        return builtin

    key: object
    entry: object
    for key, entry in _class_namespace(value).items():
        if type(key) is str and str.__eq__(key, '__module__'):
            return entry

    return None


def _least_decimal_digits(value: object, decimal_class: type) -> int:
    """
    Returns how many digits a C `Decimal` has at least, without writing it.

    The C `decimal` allocates its digits in words, exactly once they need
    more than `_DECIMAL_LEAST_WORDS`, so the size of the value counts them.
    """
    sizeof: typing.Any = _class_namespace(decimal_class)['__sizeof__']
    size: int = sizeof(value)
    # `object.__sizeof__` gives the size without the allocated words.
    words: int = (size - object.__sizeof__(value)) // _DECIMAL_WORD[0]
    if words <= _DECIMAL_LEAST_WORDS:
        return 0

    return _DECIMAL_WORD[1] * (words - 1) + 1


def _decimal_digits(
    value: object, kind: type, decimal_class: type
) -> str | None:
    """
    Returns the text of `Decimal.__str__` for a `Decimal`.

    None when the value has more digits than `_NUMBER_DIGITS`, which are
    not written: the work of writing them grows with the value.

    Raises:
        TypeError: When `Decimal.__str__` is written in Python and the
            value cannot be written from its stored fields, see
            `_python_decimal_text`.
    """
    # Only the `Decimal` of the C module `_decimal`, told by identity, is
    # written by its own methods, which read the stored digits and refuse a
    # value of another class. The type of a method tells nothing of where
    # it comes from: a class put in the module can take the slot wrapper
    # `object.__str__`, which calls the `__repr__` of the value
    # (CONT-R20-LABEL-CLASS-TRUST).
    if decimal_class is _loaded_class('_decimal', 'Decimal'):
        if _least_decimal_digits(value, decimal_class) > _NUMBER_DIGITS:
            return None

        write: typing.Any = _class_namespace(decimal_class)['__str__']
        return _plain_text(write(value))

    # Any other `Decimal`, as the one written in Python, is never asked a
    # method: that `__str__` reads the context, whose defaults a program
    # can replace, and computes with the stored fields, which can run code.
    # The text is written from the slots of an exact value.
    if kind is not decimal_class:
        raise TypeError('a Decimal subclass can intercept __str__')

    return _python_decimal_text(
        _field_reader(decimal_class, '_sign').__get__(value),
        _field_reader(decimal_class, '_int').__get__(value),
        _field_reader(decimal_class, '_exp').__get__(value),
        _field_reader(decimal_class, '_is_special').__get__(value),
    )


#: The largest exponent, either way, of a `Decimal` written in Python whose
#: text a label writes: six decimal digits. That `Decimal` keeps any `int`
#: it is given as its exponent, and writing a larger one takes time that
#: grows with it.
_DECIMAL_EXPONENT: int = 999_999
#: The text of a special `Decimal` written in Python by its stored exponent,
#: before its stored digits.
_DECIMAL_SPECIALS: dict[str, str] = {'F': 'Infinity', 'n': 'NaN', 'N': 'sNaN'}


def _python_decimal_text(
    sign: object, digits: object, exponent: object, special: object
) -> str | None:
    """
    Returns what `Decimal.__str__` written in Python writes for the fields.

    The fields are the stored `_sign`, `_int`, `_exp` and `_is_special`,
    written as that method writes them under a context of the default
    letter case, without asking a context or a method of the fields.

    None when the value has more digits than `_NUMBER_DIGITS`.

    Raises:
        TypeError: When a field is not of its exact builtin type, which the
            constructor from a tuple keeps as given and which could run
            code, or when the exponent has more than six digits.
    """
    if not (
        type(sign) is int
        and type(digits) is str
        and (type(exponent) is int or type(exponent) is str)
        and type(special) is bool
    ):
        raise TypeError('a field of the Decimal is not of a builtin type')

    if str.__len__(digits) > _NUMBER_DIGITS:
        return None

    prefix: str = '-' if sign else ''
    if special and type(exponent) is str and exponent in _DECIMAL_SPECIALS:
        # Infinity stores the digit 0 and writes none.
        shown: str = '' if exponent == 'F' else digits
        return f'{prefix}{_DECIMAL_SPECIALS[exponent]}{shown}'

    if (
        special
        or type(exponent) is not int
        or not -_DECIMAL_EXPONENT <= exponent <= _DECIMAL_EXPONENT
    ):
        raise TypeError('the Decimal has an exponent that is not written')

    # As `Decimal.__str__` places the point: in the digits for a small
    # negative exponent, and after the first digit with an exponent
    # otherwise.
    length: int = str.__len__(digits)
    leading: int = exponent + length
    point: int = leading if exponent <= 0 and leading > -6 else 1
    whole: str
    fraction: str = ''
    if point <= 0:
        whole = '0'
        fraction = '.' + '0' * -point + digits
    elif point >= length:
        whole = digits + '0' * (point - length)
    else:
        whole = digits[:point]
        fraction = '.' + digits[point:]

    shown_exponent: str = '' if leading == point else f'E{leading - point:+d}'
    return f'{prefix}{whole}{fraction}{shown_exponent}'


#: The slots of `fractions.Fraction` that a label reads.
_FRACTION_SLOTS: tuple[str, str] = ('_numerator', '_denominator')


#: The classes that `_fraction_class` recognised, by their `id`. Their
#: namespaces hold only exact `str` keys, which is checked once per class:
#: `setattr` on a class stores the name as an exact `str`, so only the
#: namespace that a class was made with can hold another key. The class is
#: held by a weak reference, compared by identity only: a dict keyed by the
#: class would hash it through its metaclass, and a strong reference would
#: keep every class alive, one per load of `fractions` and any class made
#: with the same name, module and slots (CONT-R20-FRACTION-CACHE). An entry
#: goes with its class, and the cache is emptied when it holds
#: `_FRACTION_CLASSES_LIMIT` classes. The rule of `_messages.py`.
_FRACTION_CLASSES: dict[int, weakref.ref[type]] = {}
_FRACTION_CLASSES_LIMIT: int = 16


def _known_fraction_class(cls: type) -> bool:
    """Tells whether `_fraction_class` recognised `cls` before."""
    reference: weakref.ref[type] | None = _FRACTION_CLASSES.get(id(cls))
    return reference is not None and reference() is cls


def _remember_fraction_class(cls: type) -> None:
    """Keeps a recognised class in `_FRACTION_CLASSES` while it lives."""
    key: int = id(cls)

    def forget(reference: weakref.ref[type]) -> None:
        # The class is gone, so no other class has its `id` yet. An entry
        # dropped from a full cache takes its callback with it.
        _FRACTION_CLASSES.pop(key, None)

    if len(_FRACTION_CLASSES) >= _FRACTION_CLASSES_LIMIT:
        _FRACTION_CLASSES.clear()
    _FRACTION_CLASSES[key] = weakref.ref(cls, forget)


def _exact_names(namespace: typing.Any) -> bool:
    """
    Tells whether every key of a class namespace is an exact `str`.

    A lookup by name compares the name with each stored key of the same
    hash, and a key of a `str` subclass runs its own `__eq__` there
    (CVF-FINAL-01). Only the namespace a class was made with can hold such
    a key, because `setattr` on a class stores an exact `str`. The keys are
    read by iteration, which compares nothing.
    """
    return all(type(key) is str for key in namespace)


def _fraction_class(kind: type) -> type | None:
    """
    Returns the `fractions.Fraction` among the classes of `kind`, or None.

    That is the class named `Fraction` of the module `fractions` whose
    namespace holds the slots `_numerator` and `_denominator`, by the exact
    type of their descriptors. A `Fraction` of an earlier load of the module
    counts, and so does one while `fractions` is out of `sys.modules`, as
    identity with the class of the loaded module would miss both. The
    classes, their names and their namespaces are read through the
    descriptors of `type`, never through a metaclass. The name is compared
    first, as text, and only a namespace whose keys are all exact `str` is
    asked for the slots and the module, so no key of a `str` subclass
    compares itself with them (CVF-FINAL-01). That check reads every key,
    so a class that passes is kept in `_FRACTION_CLASSES`.

    Args:
        kind (type): The type of the value.

    Returns:
        type | None: The class in the method resolution order of `kind`.
    """
    base: type
    for base in _class_chain(kind):
        # With the method of `str`, which the `__eq__` of a name of a `str`
        # subclass cannot replace (CONT-R15-05).
        if not str.__eq__(_TYPE_NAME.__get__(base), 'Fraction'):
            continue

        namespace: types.MappingProxyType[str, object] = _class_namespace(base)
        known: bool = _known_fraction_class(base)
        if not known and not _exact_names(namespace):
            continue

        module: object = namespace.get('__module__')
        if (
            all(
                type(namespace.get(name)) is types.MemberDescriptorType
                for name in _FRACTION_SLOTS
            )
            and type(module) is str
            and str.__eq__(module, 'fractions')
        ):
            if not known:
                _remember_fraction_class(base)
            return base

    return None


def _fraction_parts(
    value: object, fraction_class: type
) -> tuple[str, str] | None:
    """
    Returns the stored numerator and denominator of a `Fraction`.

    None when one of them has too many digits, see `_int_digits`.
    """
    namespace: typing.Any = _class_namespace(fraction_class)
    numerator: int = namespace['_numerator'].__get__(value)
    denominator: int = namespace['_denominator'].__get__(value)
    top: str | None = _int_digits(numerator)
    bottom: str | None = _int_digits(denominator)
    if top is None or bottom is None:
        return None

    return top, bottom


#: The `datetime` classes that are written from their fields, a subclass
#: before its base, and a field of each.
_DATETIME_CLASSES: dict[str, str] = {
    'datetime': 'year',
    'date': 'year',
    'time': 'hour',
    'timedelta': 'days',
}


#: Reads a field of a `datetime` value by its name, see `_datetime_reader`.
_FieldReader: typing.TypeAlias = collections.abc.Callable[[str], object]


def _datetime_namespaces(base: type) -> list[typing.Any]:
    """
    Returns the namespaces of a `datetime` class and its bases.

    The class is one that `_loaded_class` found, so the namespaces are
    asked only when every key is an exact `str`, see `_exact_names`.

    Raises:
        TypeError: When a namespace holds a key that is no exact `str`.
    """
    namespaces: list[typing.Any] = list(
        map(_class_namespace, _class_chain(base))
    )
    if not all(map(_exact_names, namespaces)):
        raise TypeError('a namespace with a key that is no str')

    return namespaces


def _found(namespaces: list[typing.Any], name: str) -> object:
    """Returns the first entry `name` of the namespaces, or None."""
    namespace: typing.Any
    for namespace in namespaces:
        if name in namespace:
            return namespace[name]

    return None


def _datetime_reader(
    base: type, namespaces: list[typing.Any], value: object
) -> _FieldReader:
    """
    Returns what reads the fields of a `datetime` value without its hooks.

    Each field is found in the namespaces of `base`, the class of the
    module, never of the value, so an override in a subclass plays no
    part, and is read by a getter of C or a slot. The module written in
    Python, which PyPy uses, has properties instead, which a subclass can
    intercept, so there only a value of `base` itself is read, from the
    slots of the same name with a leading underscore that the properties
    read. A property or a method of anything else, as of a class that a
    program put in the module, is never called (CONT-R20-LABEL-CLASS-TRUST)
    and raises `TypeError`, which labels the value by its type.
    """
    exact: bool = type(value) is base

    def read(name: str) -> object:
        reader: object = _found(namespaces, name)
        if not _reads_stored(reader):
            if not exact:
                raise TypeError('a datetime subclass can intercept its fields')
            reader = _found(namespaces, f'_{name}')
            if type(reader) is not types.MemberDescriptorType:
                raise TypeError(f'no stored field {name}')

        return typing.cast(typing.Any, reader).__get__(value, base)

    return read


def _nonzero(value: object) -> bool:
    """
    Tells whether a stored field of a `datetime` value is not 0.

    The classes written in Python, which PyPy uses, store the `fold` they
    were given, an `int` subclass with a `__bool__` of its own included.
    `int.__bool__` reads the stored value and asks no subclass.

    Raises:
        TypeError: When the field is not an `int`, as a `fold` of `1.0`
            is not. The value is then shown by its type.
    """
    if _is_integer(value):
        return int.__bool__(value)

    raise TypeError('a datetime field that is not an int')


def _number_text(value: object, kind: type, room: int) -> str | None:
    """
    Returns the label of a `Decimal` or a `Fraction` as its `repr` has it.

    None when the value is neither. A number with more digits than a label
    writes is shown as having too many, see `_too_many_digits`.
    """
    decimal_class: type | None = _loaded_class('decimal', 'Decimal')
    if _is_subclass(kind, decimal_class):
        digits: str | None = _decimal_digits(
            value, kind, typing.cast(type, decimal_class)
        )
        if digits is None:
            return _too_many_digits(kind, room)

        return f"Decimal('{digits}')"

    fraction_class: type | None = _fraction_class(kind)
    if fraction_class is not None:
        parts: tuple[str, str] | None = _fraction_parts(value, fraction_class)
        if parts is None:
            return _too_many_digits(kind, room)

        return f'Fraction({parts[0]}, {parts[1]})'

    return None


def _numbers(values: list[object]) -> str:
    """Returns ints as `int.__repr__` writes them, separated by commas."""
    return ', '.join(_int_text(typing.cast(int, item)) for item in values)


def _tzinfo_text(tzinfo: object, room: int) -> str:
    """
    Returns the text of an attached `tzinfo`, without asking it anything.

    `datetime.timezone.utc` and the other exact `datetime.timezone`
    instances are written from their stored offset and name, any other
    `tzinfo` by its type. No more of a name than `room` characters is
    copied.
    """
    timezone_class: type | None = _loaded_class('datetime', 'timezone')
    if timezone_class is None or type(tzinfo) is not timezone_class:
        return _type_label(tzinfo, room)
    if tzinfo is _class_entry(timezone_class, 'utc'):
        return 'datetime.timezone.utc'

    stored: tuple[object, ...] = _timezone_arguments(tzinfo, timezone_class)
    offset: object = stored[0]
    texts: list[str] = [_type_label(offset, room)]
    if type(offset) is _loaded_class('datetime', 'timedelta'):
        texts[0] = typing.cast(str, _datetime_text(offset, type(offset), room))

    texts += [
        str.__repr__(_cut_text(typing.cast(str, name), room))
        for name in stored[1:]
    ]
    return f'datetime.timezone({", ".join(texts)})'


def _timezone_arguments(tzinfo: object, zone: type) -> tuple[object, ...]:
    """
    Returns the offset of a timezone, and its name if it was given one.

    The `timezone` of the C module `_datetime`, told by identity, tells
    them with its method `__getinitargs__`, which refuses a value of
    another class. The one written in Python keeps them in slots, and a
    name of None means none was given. Anything else, such as a method of
    a class that a program put in the module, is never called: the type of
    a method tells nothing of where it comes from, and a method of `object`
    that a class takes over can call code of the class
    (CONT-R20-LABEL-CLASS-TRUST).

    Raises:
        TypeError: When the class keeps no slots to read them from, or the
            name is not a `str`.
    """
    if zone is _loaded_class('_datetime', 'timezone'):
        made_with: typing.Any = _class_namespace(zone)['__getinitargs__']
        given: tuple[object, ...] = made_with(tzinfo)
        return given

    offset: object = _field_reader(zone, '_offset').__get__(tzinfo)
    name: object = _field_reader(zone, '_name').__get__(tzinfo)
    if name is None:
        return (offset,)
    if not _is_text(name):
        raise TypeError('a timezone name that is no str')

    return offset, name


def _time_fields(
    read: _FieldReader, fold_first: bool, room: int
) -> tuple[list[object], str]:
    """
    Returns the shown time fields and the keywords of a time or datetime.

    The hour and minute, with the second when it or the microsecond is not
    0 and the microsecond when it is not 0, and the `tzinfo` and `fold`
    keywords where they apply. `fold` comes first in the `repr` of a
    `datetime` written in C.
    """
    second: object = read('second')
    microsecond: object = read('microsecond')
    fields: list[object] = [read('hour'), read('minute')]
    if _nonzero(microsecond):
        fields += [second, microsecond]
    elif _nonzero(second):
        fields.append(second)

    keywords: list[str] = []
    tzinfo: object = read('tzinfo')
    if tzinfo is not None:
        keywords.append(f', tzinfo={_tzinfo_text(tzinfo, room)}')
    if _nonzero(read('fold')):
        keywords.insert(0 if fold_first else len(keywords), ', fold=1')

    return fields, ''.join(keywords)


def _timedelta_arguments(read: _FieldReader) -> str:
    """Returns `days=`, `seconds=` and `microseconds=` that are not 0."""
    arguments: list[str] = []
    for name in ('days', 'seconds', 'microseconds'):
        amount: object = read(name)
        if _nonzero(amount):
            arguments.append(f'{name}={_numbers([amount])}')

    return ', '.join(arguments) or '0'


def _datetime_text(value: object, kind: type, room: int) -> str | None:
    """
    Returns the text of a `datetime` value as the builtin `repr` has it.

    None when the value is not a `date`, `time`, `datetime` or `timedelta`.
    No more of a name than `room` characters is copied.

    Raises:
        TypeError: When the fields are properties written in Python and
            `value` is of a subclass, which could intercept them.
    """
    base: type | None = None
    name: str = ''
    for name in _DATETIME_CLASSES:
        base = _loaded_class('datetime', name)
        if _is_subclass(kind, base):
            break
    else:
        return None

    base = typing.cast(type, base)
    namespaces: list[typing.Any] = _datetime_namespaces(base)
    # Native descriptors read the stored field, and a property written in
    # Python is not read, see `_datetime_reader`.
    native: bool = _reads_stored(_found(namespaces, _DATETIME_CLASSES[name]))
    read: _FieldReader = _datetime_reader(base, namespaces, value)
    prefix: str = (
        f'datetime.{name}'
        if kind is base
        else _type_text(kind, _TYPE_NAME, room)
    )
    if name == 'timedelta':
        return f'{prefix}({_timedelta_arguments(read)})'

    fields: list[object] = []
    keywords: str = ''
    if name != 'time':
        fields = [read(field) for field in ('year', 'month', 'day')]
    if name != 'date':
        time_fields: list[object]
        time_fields, keywords = _time_fields(
            read, native and name == 'datetime', room
        )
        fields += time_fields

    return f'{prefix}({_numbers(fields)}{keywords})'


class _Labeller:
    """
    Builds one label, under one budget for its length and depth.

    Attributes:
        used (int): The characters of the label so far.
        seen (set[int]): The `id` of every container that was opened.
    """

    def __init__(self) -> None:
        """Starts with an empty budget."""
        self.used: int = 0
        self.seen: set[int] = set()

    def left(self) -> int:
        """Returns the characters that are left of the budget."""
        return max(_LABEL_LENGTH - _LABEL_RESERVE - self.used, 0)

    def take(self, text: str) -> str:
        """Counts a text against the budget, cut to what is left of it."""
        left: int = self.left()
        if len(text) > left:
            text = text[:left] + _LABEL_MORE

        self.used += len(text)
        return text

    def label(self, value: object, depth: int) -> str:
        """Returns the label of a value, or its label by type on a failure."""
        try:
            text: str | None = self.container(value, depth)
            if text is not None:
                return text

            return self.take(self.scalar(value, self.left()))
        except Exception:
            return self.take(_type_label(value, self.left()))

    def scalar(self, value: object, room: int) -> str:
        """
        Returns the label of a value that is not a container.

        `room` is what is left of the budget. No name in the label and no
        number is written longer than that would show, see `_cut_text`,
        apart from the digits of an int, which are written up to the
        limit of `_INT_TEXT_BITS`, and of a `Decimal` up to
        `_NUMBER_DIGITS`.
        """
        kind: type = type(value)
        if value is None:
            return 'None'

        base: type
        write: typing.Any
        for base, write in _SCALARS:
            if _is_subclass(kind, base):
                if base in _SEQUENCE_SCALARS:
                    sequence: typing.Any = base
                    # A `bytearray` subclass, whose `repr` writes its name,
                    # goes through `prefix` at any length, so that the name
                    # is cut before it is written.
                    if sequence.__len__(value) > _LABEL_LENGTH or (
                        base is bytearray and kind is not bytearray
                    ):
                        return self.prefix(value, kind, sequence, write)

                written: str = write(value)
                return written

        if _is_subclass(kind, type):
            return _class_text(typing.cast(type, value), room)

        text: str | None = _number_text(value, kind, room)
        if text is None:
            text = _datetime_text(value, kind, room)
        if text is not None:
            return text

        return _type_label(value, room)

    def prefix(
        self, value: object, kind: type, base: typing.Any, write: typing.Any
    ) -> str:
        """
        Writes the start of a long text, which is all the budget can show.

        The value is not written whole and then cut. The start is a value
        of `base` itself, so the name of a `bytearray` subclass, which its
        `repr` shows, is put back from the type, cut to what is left of
        the budget. A `bytearray` subclass comes here at any length.
        """
        start: object = base.__getitem__(value, _LABEL_PREFIX)
        written: str = write(start)
        if base is bytearray and kind is not bytearray:
            name: str = _type_text(kind, _TYPE_NAME, self.left())
            written = name + written[len('bytearray') :]

        return written

    def container(self, value: object, depth: int) -> str | None:
        """
        Returns the label of a list, tuple, dict, set or frozenset.

        None when the value is not such a container.
        """
        kind: type = type(value)
        brackets: str
        prefix: str = ''
        if _is_subclass(kind, dict):
            brackets = '{}'
        elif _is_subclass(kind, list):
            brackets = '[]'
        elif _is_subclass(kind, tuple):
            brackets = '()'
        elif _is_subclass(kind, set):
            brackets = '{}'
        elif _is_subclass(kind, frozenset):
            brackets = '{}'
            prefix = 'frozenset('
        else:
            return None

        marker: str = brackets[0] + _LABEL_MORE + brackets[1]
        if (
            depth >= _LABEL_DEPTH
            or id(value) in self.seen
            or self.used >= _LABEL_LENGTH - _LABEL_RESERVE
        ):
            return self.take(marker)

        self.seen.add(id(value))
        self.used += 1 + len(prefix) * 2
        items: list[str]
        if _is_subclass(kind, dict):
            items = self.pairs(typing.cast(dict[object, object], value), depth)
        else:
            items = self.sequence(self.members(value, kind), depth)

        text: str = brackets[0] + ', '.join(items)
        if brackets == '()' and len(items) == 1:
            text += ','

        self.used += 1
        text += brackets[1]
        return f'{prefix}{text})' if prefix else text

    def members(
        self, value: object, kind: type
    ) -> collections.abc.Iterator[object]:
        """
        Returns an iterator over the items of a list, tuple or set.

        The iterator of the builtin type, not a method of `kind`.
        """
        base: type = next(
            builtin
            for builtin in (list, tuple, set, frozenset)
            if _is_subclass(kind, builtin)
        )
        iterate: typing.Any = base.__dict__['__iter__']
        found: collections.abc.Iterator[object] = iterate(value)
        return found

    def has_room(self, index: int) -> bool:
        """Returns whether the item at `index` of a container is shown."""
        return (
            index < _LABEL_ITEMS and self.used < _LABEL_LENGTH - _LABEL_RESERVE
        )

    def sequence(
        self, items: collections.abc.Iterator[object], depth: int
    ) -> list[str]:
        """Returns the labels of the items of a container that fit."""
        texts: list[str] = []
        index: int
        item: object
        for index, item in enumerate(items):
            if not self.has_room(index):
                texts.append(_LABEL_MORE)
                break

            texts.append(self.label(item, depth + 1))
            self.used += 2

        return texts

    def pairs(self, value: dict[object, object], depth: int) -> list[str]:
        """Returns the labels of the items of a dict, as `key: value`."""
        entries: collections.abc.Iterable[tuple[object, object]] = (
            dict.__dict__['items'](value)
        )
        texts: list[str] = []
        index: int
        key: object
        item: object
        for index, (key, item) in enumerate(entries):
            if not self.has_room(index):
                texts.append(_LABEL_MORE)
                break

            key_text: str = self.label(key, depth + 1)
            self.used += 2
            if self.used >= _LABEL_LENGTH - _LABEL_RESERVE:
                # The key used the budget up, the value is not visited.
                texts.append(f'{key_text}: {_LABEL_MORE}')
                break

            texts.append(f'{key_text}: {self.label(item, depth + 1)}')
            self.used += 2

        return texts


def _label(value: object) -> str:
    """
    Returns the label of a value for an error message, as `repr` writes it.

    No code of the caller runs, see the rules above `_LABEL_DEPTH`.

    >>> _label(5), _label('5'), _label([1, '2']), _label({3})
    ('5', "'5'", "[1, '2']", '{3}')
    >>> _label(10**5000)
    '<int of 16610 bits>'
    """
    return _Labeller().label(value, 0)


def _text(value: object) -> str:
    """
    Returns the label of a value for an error message, as `str` writes it.

    A `str` is the text itself, a `Decimal` its digits and a `Fraction`
    `n/d`, or `n` for a whole number, as `str` writes them, and every other
    value is written as `_label` writes it. No code of the caller runs.

    >>> _text('spam'), _text(5)
    ('spam', '5')
    """
    kind: type = type(value)
    try:
        if _is_subclass(kind, str):
            # The start only, as `_Labeller.scalar` reads a long text.
            return _Labeller().take(
                str.__getitem__(typing.cast(str, value), _LABEL_PREFIX)
            )

        # A number is cut like a str, so that no message grows with it.
        decimal_class: type | None = _loaded_class('decimal', 'Decimal')
        if _is_subclass(kind, decimal_class):
            digits: str | None = _decimal_digits(
                value, kind, typing.cast(type, decimal_class)
            )
            return _Labeller().take(
                _too_many_digits(kind) if digits is None else digits
            )

        fraction_class: type | None = _fraction_class(kind)
        if fraction_class is not None:
            parts: tuple[str, str] | None = _fraction_parts(
                value, fraction_class
            )
            if parts is None:
                return _Labeller().take(_too_many_digits(kind))

            return _Labeller().take(
                parts[0] if parts[1] == '1' else f'{parts[0]}/{parts[1]}'
            )
    except Exception:
        return _Labeller().take(_type_label(value))

    return _label(value)


def _restore_attributes(
    instance: object,
    state: typing.Any,
    inherited: collections.abc.Callable[[typing.Any], None] | None,
) -> None:
    """
    Restores the attributes of an instance from its default pickle state.

    The default state is the instance dictionary, or a tuple of that
    dictionary and the slot values when the class has slots. `pickle` and
    `copy` apply both forms themselves, but only for a class without a
    `__setstate__` of its own.

    A `__setstate__` that follows the calling class in the method resolution
    order gets the state when there is one. It would have received it if the
    calling class did not define `__setstate__`.

    Args:
        instance (object): The instance to restore.
        state (typing.Any): The default state of the instance.
        inherited (Callable[[typing.Any], None] | None): The `__setstate__`
            that follows the calling class, or None without one.
    """
    if inherited is not None:
        inherited(state)
        return

    slots: dict[str, typing.Any] | None = None
    # By its type, as `isinstance` would read a `__class__` attribute.
    given: object = state
    if _is_subclass(type(given), tuple):
        state, slots = typing.cast(
            'tuple[dict[str, typing.Any] | None, dict[str, typing.Any]]',
            state,
        )

    if state:
        vars(instance).update(state)

    if slots:
        for name, value in slots.items():
            setattr(instance, name, value)


def _put_back(
    error: BaseException, step: collections.abc.Callable[[], object]
) -> None:
    """
    Puts an item back after a failed value cast and keeps the cast's error.

    The error of the cast is the one that the caller raises. An error of
    the step, which can come from the `__hash__` of a key that the cast
    broke, is attached to it as its `__context__`, in front of the context
    it had, see `_chain`. The item is lost in that case: a `dict` cannot
    store an item without hashing its key.

    Every error of the step is caught, an interruption such as
    `KeyboardInterrupt` included, because the caller raises the error of
    the cast right after this, as the cast's own error is the one that
    `pop` and `popitem` raise. The interruption is not lost: it travels
    as the context of that error.

    Args:
        error (BaseException): The error of the cast, which the caller
            raises after this.
        step (Callable[[], object]): Puts the item back.
    """
    try:
        step()
    except BaseException as failure:
        _chain(error, failure)


def _store_again(
    dictionary: dict[typing.Any, typing.Any],
    key: object,
    stored: object,
    error: BaseException,
) -> None:
    """
    Puts an item that `pop` removed back with `dict.setdefault`.

    Args:
        dictionary (dict[typing.Any, typing.Any]): The dictionary.
        key (object): The key, as it was removed.
        stored (object): The value, as it was stored.
        error (BaseException): The error of the value cast, see
            `_put_back`.
    """
    _put_back(error, lambda: _DICT_SETDEFAULT(dictionary, key, stored))


#: The descriptor that stores the context of an exception. Read and written
#: through it, a `__getattribute__` or `__setattr__` of an exception class
#: cannot refuse or change the context.
_CONTEXT: types.GetSetDescriptorType = vars(BaseException)['__context__']


def _chain(error: BaseException, failure: BaseException) -> None:
    """
    Attaches a later failure to an error as its context, in front of it.

    The failure gets the context that the error had, and the error gets the
    failure. Both are written through the descriptor of `BaseException`,
    so the error that the caller raises stays the same object whatever
    the exception classes do. A failure that is the error itself, or that
    the context of the error already holds, is not attached, because that
    would make an exception its own context.

    Args:
        error (BaseException): The error that the caller raises.
        failure (BaseException): The error that happened after it.
    """
    context: BaseException | None = _CONTEXT.__get__(error)
    # The identities of the chain, which a context set by hand can turn
    # into a loop.
    visited: set[int] = {id(error)}
    seen: BaseException | None = context
    while seen is not None and id(seen) not in visited:
        visited.add(id(seen))
        seen = _CONTEXT.__get__(seen)

    if id(failure) in visited:
        return

    _CONTEXT.__set__(failure, context)
    _CONTEXT.__set__(error, failure)


def _identity_delta(
    before: list[HT], after: list[HT]
) -> tuple[list[HT], list[HT]]:
    """
    Compares two states of a list by the identity of their items.

    Only `id` is called, so no method of an item runs. An object that a
    list holds twice counts twice.

    Args:
        before (list[HT]): The items before a write.
        after (list[HT]): The items after it.

    Returns:
        tuple[list[HT], list[HT]]: The items that left the list and the
            items that entered it.
    """
    pending: dict[int, list[HT]] = {}
    item: HT
    for item in before:
        pending.setdefault(id(item), []).append(item)

    entered: list[HT] = []
    for item in after:
        waiting: list[HT] | None = pending.get(id(item))
        if waiting:
            waiting.pop()
        else:
            entered.append(item)

    left: list[HT] = [item for waiting in pending.values() for item in waiting]
    return left, entered


class _StoredMembers(set[typing.Any]):
    """
    The membership of a `UniqueList` while a list base initialises it.

    The base can empty the list with `list.__init__`, which `UniqueList`
    does not see, and then add items through the writes of `UniqueList`.
    Every lookup builds the set again from the items the list stores, so
    a write asks the list as it is, as 4.2.2 did by starting from an empty
    membership, and an item the base kept is still found. The membership
    after the base returned is derived from the change of the list, see
    `UniqueList._settle_base`, so this set is used only for the lookups
    of the writes during the call.
    """

    __slots__ = ('_owner',)

    def __init__(self, owner: list[typing.Any]) -> None:
        """
        Starts from the items the list stores.

        Args:
            owner (list[typing.Any]): The list whose items are the members.
        """
        super().__init__(_LIST_COPY(owner))
        self._owner: list[typing.Any] = owner

    def __contains__(self, value: object) -> bool:
        """
        Tells whether the list stores an item equal to the value now.

        Args:
            value (object): The value to look up.

        Returns:
            bool: True when an item the list stores now equals the value.
        """
        base: type[set[typing.Any]] = set
        base.clear(self)
        base.update(self, _LIST_COPY(self._owner))
        return base.__contains__(self, value)


def _strict_members(items: list[HT]) -> set[HT]:
    """
    Builds the membership of the given items, which have to be unique.

    Args:
        items (list[HT]): The stored items.

    Returns:
        set[HT]: A new set of the items.

    Raises:
        ValueError: If two of the items are equal.
    """
    # The set of all of them at once, which is as long as the items when
    # none of them repeats another.
    members: set[HT] = set(items)
    if len(members) == len(items):
        return members

    members = set()
    item: HT
    for item in items:
        if item in members:
            raise ValueError(f'Duplicate value: {_text(item)}')

        members.add(item)

    # The items compared otherwise the second time, which is not supported.
    return members


def _survivor_members(
    items: list[HT],
) -> tuple[set[HT] | None, BaseException | None]:
    """
    Builds the membership of the items that stay after a removal.

    A removal keeps its result whatever happens here, as in 4.2.2. When
    the `__hash__` or `__eq__` of an item raises, there is no membership:
    the caller keeps the one of before the removal, as 4.2.2 did. Leaving
    such an item out would make a lookup of it answer False once its hash
    works again, while the list still holds it.

    An interruption that is not an `Exception`, such as
    `KeyboardInterrupt`, is returned, so that the caller puts the
    membership in place before it passes it on.

    Args:
        items (list[HT]): The stored items.

    Returns:
        tuple[set[HT] | None, BaseException | None]: A new set of the items,
            or None when one of them raised, and the interruption, if any.
    """
    try:
        return set(items), None
    except Exception:
        return None, None
    except BaseException as interrupt:
        return None, interrupt


def _reconciled(
    saved: set[HT],
    left: list[HT],
    entered: list[HT],
    after: list[HT],
    removal: bool,
) -> tuple[set[HT] | None, BaseException | None]:
    """
    Derives the membership after a write from the change of the storage.

    See `_applied_delta` for how. A removal keeps what it removed whatever
    happens to the membership, so when any step of the delta raises for
    one, for an object that left or for one that a cooperative removal
    put in, the membership is built from the stored items instead, see
    `_survivor_members`. An error that is not an `Exception` is passed on
    once that membership is in place.

    Args:
        saved (set[HT]): The members before the write.
        left (list[HT]): The objects that left the storage.
        entered (list[HT]): The objects that entered it.
        after (list[HT]): The stored items after the write.
        removal (bool): True for a removal, see `UniqueList._through_base`.

    Returns:
        tuple[set[HT] | None, BaseException | None]: The new membership, or
            None for a removal whose survivors cannot be members, which
            keeps the membership of before the write, and an interruption
            to pass on once the membership is in place.

    Raises:
        ValueError: If an object that entered a write other than a removal
            is a duplicate.
    """
    if not removal:
        return _applied_delta(saved, left, entered, after), None

    try:
        return _applied_delta(saved, left, entered, after), None
    except BaseException as error:
        rebuilt: set[HT] | None
        interrupt: BaseException | None
        rebuilt, interrupt = _survivor_members(after)
        if not _is_subclass(type(error), Exception):
            interrupt = error
        return rebuilt, interrupt


def _applied_delta(
    saved: set[HT],
    left: list[HT],
    entered: list[HT],
    after: list[HT],
) -> set[HT]:
    """
    Applies the change of the storage to a copy of the membership.

    The objects that left are taken out of a copy of the membership of
    before the write, and the objects that entered are added, each after
    a check that it is not a duplicate. Nothing else is hashed. When an
    object that left was not found, because its hash changed after it was
    added, the membership is built from the stored items with a check for
    duplicates instead, see `_strict_members`.

    Args:
        saved (set[HT]): The members before the write.
        left (list[HT]): The objects that left the storage.
        entered (list[HT]): The objects that entered it.
        after (list[HT]): The stored items after the write.

    Returns:
        set[HT]: The new membership.

    Raises:
        ValueError: If an object that entered is a duplicate.
    """
    members: set[HT] = saved.copy()
    item: HT
    for item in left:
        members.discard(item)

    if len(members) != len(saved) - len(left):
        # An object that left was not found, because its hash changed.
        return _strict_members(after)

    for item in entered:
        if item in members:
            raise ValueError(f'Duplicate value: {_text(item)}')
        members.add(item)
    return members


def _checked_on_duplicate(on_duplicate: object) -> OnDuplicate:
    """
    Returns a duplicate policy after checking that it is a known one.

    Any other value, a misspelled `'Raise'` for example, would silently
    behave as a mix of both policies.

    The policy has to be a string with the text of one of the two
    literals, and the literal itself is returned. An object that only
    compares equal to a literal is refused, because its own `__eq__` can
    answer differently the next time the policy is read.

    Args:
        on_duplicate (object): The policy to check.

    Returns:
        OnDuplicate: The policy, `'ignore'` or `'raise'`.

    Raises:
        ValueError: If the policy is neither `'ignore'` nor `'raise'`.
    """
    # The type itself, as `isinstance` would read a `__class__` attribute.
    # The callers answer the literals themselves before they get here.
    if _is_text(on_duplicate):
        # Compared as plain text, without the `__eq__` of a subclass.
        if str.__eq__(on_duplicate, _IGNORE):
            return _IGNORE

        if str.__eq__(on_duplicate, _RAISE):
            return _RAISE

    raise ValueError(
        f"on_duplicate must be 'ignore' or 'raise', got {_label(on_duplicate)}"
    )


def _refuse(value: object, policy: object) -> None:
    """
    Applies a duplicate policy to a value that is a member already.

    The callers read `on_duplicate` once and skip this call for the literal
    `'ignore'` that `__init__` stores. The literal `'raise'` needs no check
    either, see `UniqueList._duplicate_policy`.

    Args:
        value (object): The value that was refused.
        policy (object): The value of `on_duplicate`.

    Raises:
        ValueError: If the policy is `'raise'`, or is no policy at all.
    """
    if policy is _RAISE or _checked_on_duplicate(policy) == _RAISE:
        raise ValueError(f'Duplicate value: {_text(value)}')


def _resolved_index(index: typing.SupportsIndex) -> typing.SupportsIndex:
    """
    Reads an index once.

    An index can be any object with an `__index__` method, and that method
    can return something else every time or change the list it is used
    on. Reading it once makes a lookup and the write that follows it use
    the same position.

    An object without an `__index__` method is returned as it is, so that
    the list refuses it with its own error. Whether it has one is read
    from the namespaces of its class and bases, see `_has_index`, and the
    method runs once. The callers skip this for an int, which is its own
    index.

    Args:
        index (typing.SupportsIndex): The index as it was given.

    Returns:
        typing.SupportsIndex: The index as an integer, or the object
            itself when it cannot be an index.
    """
    if _has_index(index):
        return operator.index(index)

    return index


def _has_index(value: object) -> bool:
    """
    Tells whether an object can be read as an index.

    The interpreter reads an index through the `__index__` method that the
    namespace of its class or of one of its bases defines. Attribute
    lookup on the class can answer otherwise: a metaclass with its own
    `__getattribute__` can hide the method from `hasattr`, while the
    interpreter still calls it. The namespaces are read the way `type`
    stores them instead.

    Args:
        value (object): The index, or a part of a slice.

    Returns:
        bool: True when the interpreter reads the object as an index.
    """
    return any(
        '__index__' in _class_namespace(base)
        for base in _class_chain(type(value))
    )


def _slice_part(part: object) -> int | None:
    """
    Reads one part of a slice once, as an integer or `None`.

    A part that is neither `None` nor an integer is handed to a list,
    which refuses it with the error of the running interpreter.

    Args:
        part (object): The start, the stop or the step of a slice.

    Returns:
        int | None: The part as an integer, or `None` for a part that was
            left out.

    Raises:
        TypeError: If the part is neither `None` nor an integer.
    """
    if part is None or type(part) is int:
        # An int is its own index, and reading it runs no code.
        return part

    if not _has_index(part):
        refusing: list[object] = []
        refused: typing.Any = part
        operator.getitem(refusing, slice(refused))

    return operator.index(typing.cast('typing.SupportsIndex', part))


def _resolved_slice(indices: slice) -> slice:
    """
    Returns a slice with every part read once, as an integer or `None`.

    A part of a slice can be any object with an `__index__` method, and
    that method can return something else every time or change the
    container it is used on. Reading each part once makes every later use
    of the slice select the same positions.

    The parts are read as a list reads them: the step first, which is
    refused right away when it is zero, followed by the start and the
    stop. A list raises the errors, so they are those of the running
    interpreter.

    Args:
        indices (slice): The slice as it was given.

    Returns:
        slice: A slice of integers and `None` values.

    Raises:
        TypeError: If a part is neither `None` nor an integer.
        ValueError: If the step is zero.
    """
    step: object = indices.step
    start: object = indices.start
    stop: object = indices.stop
    if (
        (step is None or (type(step) is int and step != 0))
        and (start is None or type(start) is int)
        and (stop is None or type(stop) is int)
    ):
        # Reading such parts runs no code, and a slice cannot change.
        return indices

    step = _slice_part(step)
    if step == 0:
        refusing: list[object] = []
        operator.getitem(refusing, slice(None, None, step))

    return slice(_slice_part(start), _slice_part(stop), step)


#: The descriptor that gives the namespace of a class. Read through it, a
#: `__getattribute__` of a metaclass cannot change the namespace, as it
#: can for `vars(klass)`.
_CLASS_NAMESPACE: types.GetSetDescriptorType = vars(type)['__dict__']
#: The descriptor that gives the method resolution order of a class, for
#: the same reason.
_CLASS_MRO: types.GetSetDescriptorType = vars(type)['__mro__']
#: The classes whose methods are the built-in path of a package class, see
#: `_base_methods`.
_BUILTIN_OWNERS: tuple[type, ...] = (list, dict, collections.deque, object)
#: The attribute lookup of `type` itself, which a metaclass cannot replace.
_CLASS_ATTRIBUTE: typing.Any = vars(type)['__getattribute__']
#: The methods of `list` itself, for the writes and reads of the storage of
#: a `UniqueList` that no subclass or list base after it may answer.
_LIST_COPY: typing.Any = vars(list)['copy']
_LIST_SETITEM: typing.Any = vars(list)['__setitem__']
_LIST_GETITEM: typing.Any = vars(list)['__getitem__']
_LIST_DELITEM: typing.Any = vars(list)['__delitem__']
_LIST_LEN: typing.Any = vars(list)['__len__']
_LIST_APPEND: typing.Any = vars(list)['append']
_LIST_INSERT: typing.Any = vars(list)['insert']
_LIST_POP: typing.Any = vars(list)['pop']
_LIST_CLEAR: typing.Any = vars(list)['clear']
_LIST_REVERSE: typing.Any = vars(list)['reverse']
_LIST_SORT: typing.Any = vars(list)['sort']
_LIST_ITER: typing.Any = vars(list)['__iter__']
_LIST_INDEX: typing.Any = vars(list)['index']
_LIST_INIT: typing.Any = vars(list)['__init__']
#: The number of items that a deque stores, read without the `__len__` of a
#: subclass.
_DEQUE_LEN: typing.Any = vars(collections.deque)['__len__']
_DEQUE_GETITEM: typing.Any = vars(collections.deque)['__getitem__']
_DEQUE_POP: typing.Any = vars(collections.deque)['pop']
_DEQUE_POPLEFT: typing.Any = vars(collections.deque)['popleft']
_DEQUE_APPENDLEFT: typing.Any = vars(collections.deque)['appendleft']
_DEQUE_ROTATE: typing.Any = vars(collections.deque)['rotate']
_DEQUE_SETITEM: typing.Any = vars(collections.deque)['__setitem__']
_DEQUE_DELITEM: typing.Any = vars(collections.deque)['__delitem__']
_DEQUE_INSERT: typing.Any = vars(collections.deque)['insert']
_DEQUE_MAXLEN: typing.Any = vars(collections.deque)['maxlen']
_DEQUE_EQ: typing.Any = vars(collections.deque)['__eq__']
_DEQUE_ITER: typing.Any = vars(collections.deque)['__iter__']
_DEQUE_REVERSED: typing.Any = vars(collections.deque)['__reversed__']


def _sorts_by_position() -> bool:
    """
    Tells whether `list.sort` takes `key` and `reverse` by position.

    CPython refuses a positional argument before it reads one, and PyPy
    takes `key` and `reverse` by position as well.

    Returns:
        bool: True when `list.sort` accepts a positional `key`.
    """
    try:
        _LIST_SORT([], None)
    except TypeError:
        return False

    return True


#: Whether `list.sort` takes `key` and `reverse` by position, as on PyPy.
_SORT_BY_POSITION: bool = _sorts_by_position()


def _descending(reverse: object) -> bool:
    """
    Reads a `reverse` argument of `list.sort` as the interpreter reads it.

    `True` and `False` are read without a call. Any other object is read
    by a list of two numbers, so its `__bool__` or `__index__` method runs
    once and the objects that `list.sort` refuses are refused.

    Args:
        reverse (object): The argument as the caller passed it.

    Returns:
        bool: True for a descending sort.
    """
    if reverse is False:
        return False
    elif reverse is True:
        return True

    probe: list[int] = [0, 1]
    probe.sort(reverse=typing.cast(bool, reverse))
    return probe[0] == 1


def _read_sort_reverse(
    args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
) -> tuple[tuple[typing.Any, ...], dict[str, typing.Any]]:
    """
    Reads the `reverse` of a sort with positional arguments, as on PyPy.

    A form that `list.sort` takes there, `key` and `reverse` by position
    or `key` by position and `reverse` by keyword, gets `reverse` read
    here, so that its `__bool__` or `__index__` method runs before the
    membership stands aside, and the result in its place. Any other form
    is returned as it is, for `list.sort` to refuse.

    Args:
        args (tuple[typing.Any, ...]): The positional arguments.
        kwargs (dict[str, typing.Any]): The keyword arguments.

    Returns:
        tuple[tuple[typing.Any, ...], dict[str, typing.Any]]: The
            arguments, with `reverse` read when the form names it once.
    """
    if len(args) > 2 or not _SORT_KEYWORDS.issuperset(kwargs):
        return args, kwargs

    named: tuple[str, ...] = ('key', 'reverse')[: len(args)]
    if any(name in kwargs for name in named):
        return args, kwargs

    if len(args) == 2:
        return (args[0], _descending(args[1])), kwargs

    if 'reverse' in kwargs:
        return args, {**kwargs, 'reverse': _descending(kwargs['reverse'])}

    return args, kwargs


#: Searches an iterator in order as `list.remove` does, see
#: `UniqueList.remove`.
_INDEX_OF: typing.Any = operator.indexOf


#: Describes a list iterator, see `_searched_to_the_end`.
_LIST_ITERATOR_REDUCE: typing.Any = vars(type(iter([])))['__reduce__']
#: The message of the error that `list.remove` of CPython gives a miss. It
#: names no value, so no `__repr__` of the value runs for it.
_REMOVE_MISS: str = 'list.remove(x): x not in list'
#: `list.remove` itself, which CPython runs with the search and the
#: message of `UniqueList.remove`, see there.
_LIST_REMOVE: typing.Any = vars(list)['remove']
#: Whether `list.remove` is the one of CPython, whose miss names no value.
_REMOVES_LIKE_CPYTHON: bool = sys.implementation.name == 'cpython'


def _searched_to_the_end(iterator: object, items: list[typing.Any]) -> bool:
    """
    Tells whether a search ran out of items, by the state of its iterator.

    `operator.indexOf` raises the same `ValueError` for a miss as a
    comparison can (CONT-R20-REMOVE-MISS). A miss asks the list iterator
    for the item after the last one, which lets go of the list, and the
    description of the iterator then holds an empty sequence. A comparison
    that raises leaves the iterator on its item, still holding `items`.
    The description is read with the method of the list iterator itself,
    which runs no code of an item.

    Args:
        iterator (object): The list iterator that the search used.
        items (list[typing.Any]): The list it iterates.

    Returns:
        bool: True when the search met every item and found none.
    """
    described: tuple[typing.Any, ...] = _LIST_ITERATOR_REDUCE(iterator)
    return described[1][0] is not items


def _class_chain(klass: type) -> tuple[type, ...]:
    """
    Returns the method resolution order of a class as `type` stores it.

    Args:
        klass (type): The class to read the order of.

    Returns:
        tuple[type, ...]: The class itself followed by its bases.
    """
    chain: tuple[type, ...] = _CLASS_MRO.__get__(klass, type)
    return chain


def _class_namespace(klass: type) -> types.MappingProxyType[str, object]:
    """
    Returns the namespace of a class as `type` stores it.

    Args:
        klass (type): The class to read the namespace of.

    Returns:
        types.MappingProxyType[str, object]: The names that the class
            itself defines, without those of its bases.
    """
    namespace: types.MappingProxyType[str, object] = _CLASS_NAMESPACE.__get__(
        klass, type
    )
    return namespace


def _defining_class(klass: type, name: str, after: type | None = None) -> type:
    """
    Returns the class whose own namespace provides an attribute of a class.

    The method resolution order and the namespaces are read through the
    descriptors of `type`, so a metaclass cannot report another definition
    than the one the interpreter uses, as it can for `getattr`.

    Args:
        klass (type): The class to look the attribute up on.
        name (str): The name of the attribute, which a base of every class
            this module looks at defines.
        after (type | None, optional): Look only at the classes that follow
            this one in the method resolution order of `klass`, as `super()`
            in a method of this class does. Defaults to every class.

    Returns:
        type: The first class in the method resolution order of `klass`
            whose namespace holds `name`.
    """
    chain: tuple[type, ...] = _CLASS_MRO.__get__(klass, type)
    start: int = 0
    if after is not None:
        # Compared by identity, as `super()` does, past the class itself.
        while chain[start] is not after:
            start += 1
        start += 1

    namespace: typing.Any = _CLASS_NAMESPACE.__get__
    # A plain loop: the same lookups as a generator with `next`, without
    # creating one. Some class holds the name, so the loop ends in a return.
    base: type
    while True:
        base = chain[start]
        if name in namespace(base, type):
            return base

        start += 1


def _provided_after(klass: type, name: str, after: type) -> bool:
    """
    Tells whether a class after another one in the MRO defines a name.

    For a name that neither the builtin nor `object` has to define, such
    as `__setstate__`, which `_defining_class` cannot look up. The order
    and the namespaces are read as there, through the descriptors of
    `type`, and the classes are compared by identity.

    Args:
        klass (type): The class to look the name up on.
        name (str): The name of the attribute.
        after (type): The class in the method resolution order of `klass`
            after which to look, as `super()` in a method of it does.

    Returns:
        bool: True when a class after `after` holds `name` in its own
            namespace.
    """
    chain: tuple[type, ...] = _CLASS_MRO.__get__(klass, type)
    start: int = 0
    while chain[start] is not after:
        start += 1

    namespace: typing.Any = _CLASS_NAMESPACE.__get__
    return any(name in namespace(base, type) for base in chain[start + 1 :])


def _base_methods(
    klass: type, package: type, names: collections.abc.Iterable[str]
) -> frozenset[str]:
    """
    Returns which of the methods a base after a package class defines.

    Such a base, a mixin between the package class and the builtin it is
    built on, gets the calls of those methods with the arguments of the
    caller, as it did in 4.2.2. A method that only the builtin or `object`
    defines is not one of them.

    Args:
        klass (type): The class that is created.
        package (type): The class of this module that `super()` starts
            after.
        names (Iterable[str]): The names of the methods to look up.

    Returns:
        frozenset[str]: The names that a class after `package` provides.
    """
    return frozenset(
        name
        for name in names
        if _defining_class(klass, name, package) not in _BUILTIN_OWNERS
    )


def _instance_attributes(instance: object) -> dict[str, typing.Any]:
    """
    Returns the instance dictionary of an object as it is stored.

    The dictionary is read through the descriptor that the interpreter
    creates for it, the first one in the method resolution order of the
    class that belongs to a class in that order. The interpreter gives a
    class whose instances have a dictionary a descriptor of this kind, and
    its `__objclass__` is that class, or `object` from Python 3.15 on,
    where one descriptor serves every class. A property or any other
    object that a subclass stores under the name is something else, and so
    is the descriptor of an unrelated class that a subclass stores under
    it, which does not apply to its instances. Attribute lookup does not
    run, so neither a `__getattribute__` nor a `__dict__` property of a
    subclass, which hides that descriptor, can hand out another mapping, as
    both can for `vars(instance)`.

    Args:
        instance (object): An object whose class gives its instances a
            dictionary, as every class in this module does.

    Returns:
        dict[str, typing.Any]: The instance dictionary itself.
    """
    owner: type = type(instance)
    chain: tuple[type, ...] = _CLASS_MRO.__get__(owner, type)
    namespace: typing.Any = _CLASS_NAMESPACE.__get__
    # One loop, without a generator or a call per class.
    klass: type
    position: int = 0
    while True:
        # Some class in the order has the descriptor, so the loop ends in
        # a return.
        klass = chain[position]
        position += 1
        member: object = namespace(klass, type).get('__dict__')
        if type(member) is not types.GetSetDescriptorType:
            continue

        storage: typing.Any = member
        objclass: typing.Any = storage.__objclass__
        for base in chain:
            if base is objclass:
                attributes: dict[str, typing.Any] = storage.__get__(
                    instance, owner
                )
                return attributes


def _copy_attributes(source: object, target: object) -> None:
    """
    Copies the instance attributes of an object to another of its class.

    The instance dictionary is copied shallowly, followed by every slot
    that holds a value, for each class in the method resolution order. No
    method of the class or of its metaclass runs, so neither can change
    what is copied: the dictionaries are read through the descriptor of
    their class, see `_instance_attributes`, and the method resolution
    order and the class namespaces through the descriptors of `type`.

    The slots are taken from the descriptors that a class with `__slots__`
    gets for them, found by their exact type in the namespace of each class,
    and each one is read and written through its own descriptor. The
    declaration itself is not read: it can be an iterator that is used up
    when the class exists, or be deleted from the class, which keeps its
    slots. A subclass can declare a name again, which hides the slot of its
    parent from `getattr` while both hold a value. A descriptor counts only
    in the namespace of the class it names as its `__objclass__`: one that
    a class stores of another, unrelated class does not apply to its
    instances. Any other object in a namespace is passed over by its type,
    without reading an attribute of it.

    Args:
        source (object): The instance to read the attributes from.
        target (object): A new instance of the same class.
    """
    _instance_attributes(target).update(_instance_attributes(source))
    klass: type
    for klass in _class_chain(type(source)):
        if id(klass) in _SLOTLESS_CLASSES:
            # No descriptor of a slot of this class exists, see
            # `_SLOTLESS_CLASSES`.
            continue

        namespace: types.MappingProxyType[str, object] = _class_namespace(
            klass
        )
        member: object
        for member in namespace.values():
            # `__dict__` and `__weakref__` can be named as slots too. They
            # get another kind of descriptor and are skipped here: the
            # dictionary is copied above and weak references stay with
            # their object. So is the slot of another class.
            if (
                type(member) is not types.MemberDescriptorType
                or member.__objclass__ is not klass
            ):
                continue

            try:
                value: object = member.__get__(source, klass)
            except AttributeError:
                # A slot that was never set.
                continue

            member.__set__(target, value)


def _take_stored(
    target: dict[typing.Any, typing.Any],
    source: dict[typing.Any, typing.Any],
) -> None:
    """
    Adds the items of a dictionary to another one as they are stored.

    Both sides go through `dict` itself. An `__iter__`, `__getitem__` or
    `__setitem__` of a subclass does not run, so nothing is cast.

    A source whose class keeps the `__iter__` of `dict` is taken over by
    `dict.update`, which copies an entry with the hash it was stored
    under. A copy into an empty dictionary therefore does not call the
    `__hash__` of a key, and a key that can no longer be hashed is copied
    like any other. Which `__iter__` the class has is read from the
    namespaces of its method resolution order, see `_defining_class`,
    because a metaclass can report the one of `dict` for a class that has
    its own.

    For a source with an `__iter__` of its own, `dict.update` reads
    through the `keys` and `__getitem__` of that class. Its stored items
    are read and stored one by one instead, which hashes every key again
    and raises for a key that can no longer be hashed.

    Args:
        target (dict[typing.Any, typing.Any]): The dictionary to add the
            items to.
        source (dict[typing.Any, typing.Any]): The dictionary to read the
            stored items from.
    """
    base: type[dict[typing.Any, typing.Any]] = dict
    if _defining_class(type(source), '__iter__') is base:
        base.update(target, source)
        return

    key: typing.Any
    value: typing.Any
    for key, value in base.items(source):
        base.__setitem__(target, key, value)


#: The methods of a `CastedDictBase` that a dict base after it can take
#: over, see `CastedDictBase.__init_subclass__`.
_COOPERATIVE_DICT_METHODS: frozenset[str] = frozenset(
    (
        '__reduce__',
        '__reduce_ex__',
        '__contains__',
        '__getitem__',
        '__setitem__',
        'setdefault',
        'copy',
        '__or__',
        '__ror__',
        '__eq__',
        '__ne__',
    )
)
#: The storage methods that `CastedDictBase.setdefault` called in 4.2.2,
#: and `setdefault` itself, which it did not call.
_DICT_STORAGE_METHODS: frozenset[str] = frozenset(
    ('__contains__', '__getitem__', '__setitem__', 'setdefault')
)


class CastedDictBase(dict[KT, VT], abc.ABC):
    """
    Abstract base class for dictionaries that cast keys and values.

    `copy()` and `d | other` return a dictionary of the same class with the
    same casts. The items stored in `d` are taken over as they are, so a
    cast is never applied to a value a second time. The items of `other` go
    through `update`, which casts them and can raise, unless `other` is of
    the same class with the identical casts. `other | d` with a plain `dict`
    on the left returns a plain `dict`. `==` and `!=` compare the items as a
    read returns them, wherever the comparison reaches this class: with the
    casted dictionary on the left, and on the right of a `dict`, another
    casted dictionary or a mapping that compares through `dict` or through
    `__getitem__`. A `dict` subclass on the left that is not a parent of
    this class, such as `collections.OrderedDict` or
    `collections.defaultdict`, runs its own comparison first, and that
    compares the stored values.

    Attributes:
        _key_cast (KT_cast[KT]): Callable to cast dictionary keys.
        _value_cast (VT_cast[VT]): Callable to cast dictionary values.

    Methods::

        __init__(key_cast: KT_cast[KT] = None, value_cast: VT_cast[VT] = None,
            *args: DictUpdateArgs[KT, VT], **kwargs: VT) -> None:
            Initializes the dictionary with optional key and value casting
            callables.
        update(*args: DictUpdateArgs[typing.Any, typing.Any],
            **kwargs: typing.Any) -> None:
            Updates the dictionary with the given arguments.
        __setitem__(key: typing.Any, value: typing.Any) -> None:
            Sets the item in the dictionary, casting the key if a key cast
            callable is provided.
    """

    # The casts default to `None` on the class so that a dict which `pickle`
    # created without calling `__init__` can already store items.
    _key_cast: KT_cast[KT] = None
    _value_cast: VT_cast[VT] = None
    #: The methods that a dict base after this class provides, see
    #: `__init_subclass__`.
    _cooperative: typing.ClassVar[frozenset[str]] = frozenset()
    #: Whether such a base provides a storage method that `setdefault`
    #: calls, see `_DICT_STORAGE_METHODS`.
    _stores_through_base: typing.ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: typing.Any) -> None:
        """
        Records which methods a dict base after this class provides.

        Such a base, a mixin between `CastedDictBase` and `dict`, gets the
        calls of those methods through `super()`, see `_base_methods`. It
        is decided once per class, as for `UniqueList`.

        Args:
            **kwargs (typing.Any): Passed on to the next class.
        """
        super().__init_subclass__(**kwargs)
        cls._cooperative = _base_methods(
            cls, CastedDictBase, _COOPERATIVE_DICT_METHODS
        )
        cls._stores_through_base = not cls._cooperative.isdisjoint(
            _DICT_STORAGE_METHODS
        )

    def __init__(
        self,
        key_cast: KT_cast[KT] = None,
        value_cast: VT_cast[VT] = None,
        *args: DictUpdateArgs[KT, VT],
        **kwargs: VT,
    ) -> None:
        """
        Initializes the CastedDictBase with optional key and value
        casting callables.

        Args:
            key_cast (KT_cast[KT], optional): Callable to cast
                dictionary keys. Defaults to None.
            value_cast (VT_cast[VT], optional): Callable to cast
                dictionary values. Defaults to None.
            *args (DictUpdateArgs[KT, VT]): Arguments to initialize
                the dictionary.
            **kwargs (VT): Keyword arguments to initialize the
                dictionary.

        Raises:
            TypeError: If `key_cast` or `value_cast` is neither None nor
                callable. The initial data comes after both casts, so a
                mapping in the first position is refused instead of being
                taken for a cast.
        """
        # Written out for both casts, in this order: a loop over a tuple of
        # pairs costs more than the check itself.
        if key_cast is not None and not callable(key_cast):
            raise TypeError(
                f'key_cast must be callable or None, got {_label(key_cast)}'
            )

        if value_cast is not None and not callable(value_cast):
            raise TypeError(
                'value_cast must be callable or None, '
                f'got {_label(value_cast)}'
            )

        self._value_cast = value_cast
        self._key_cast = key_cast
        self.update(*args, **kwargs)

    def update(
        self,
        *args: DictUpdateArgs[typing.Any, typing.Any],
        **kwargs: typing.Any,
    ) -> None:
        """
        Updates the dictionary with the given arguments.

        Args:
            *args (DictUpdateArgs[typing.Any, typing.Any]): Arguments to update
                the dictionary.
            **kwargs (typing.Any): Keyword arguments to update the dictionary.
        """
        # Keyword arguments are applied last so that they win, as they do
        # for `dict.update`.
        positional: dict[typing.Any, typing.Any] = {}
        positional.update(*args)
        for key, value in positional.items():
            self[key] = value

        for key, value in kwargs.items():
            self[key] = value

    def setdefault(self, key: typing.Any, default: typing.Any = None) -> VT:
        """
        Stores the default through the casts when the key is missing.

        A default of `None` is stored as `None` without casting it, so that
        `setdefault(key)` works for every value cast.

        The key is cast once. For a missing key the return value is worked
        out before the default is stored, so a default that a cast refuses
        raises and leaves the dictionary unchanged.

        A cast is free to store a value under the missing key itself. That
        value stays, and it is the one that is returned.

        A dict base after this class with a `__contains__`, `__getitem__`,
        `__setitem__` or `setdefault` of its own gets the calls of 4.2.2
        with the cast key, see `_setdefault_through_base`, so that a base
        that checks what it stores checks the default as well. Its
        `setdefault` is not called, as in 4.2.2.

        Args:
            key (typing.Any): The key to look up, before casting.
            default (typing.Any, optional): The value to store when the key
                is missing. Defaults to None.

        Returns:
            VT: The value under the key, as indexing returns it.
        """
        if self._key_cast is not None:
            key = self._key_cast(key)

        if self._stores_through_base:
            through: VT = self._setdefault_through_base(key, default)
            return through

        # One lookup in `dict` itself, which `super()` reaches here.
        present: typing.Any = _DICT_GET(self, key, _MISSING)
        if present is not _MISSING:
            kind: type[CastedDictBase[KT, VT]] = type(self)
            if kind is CastedDict:
                # It reads values as they are stored.
                stored_value: VT = present
                return stored_value

            if kind is LazyCastedDict:
                # As `_cast_read_value` of that class does.
                if present is None or self._value_cast is None:
                    unchanged: VT = typing.cast('VT', present)
                    return unchanged

                cast: VT = self._value_cast(present)
                return cast

            found: VT = self._cast_read_value(present)
            return found

        stored: typing.Any = default
        if default is not None:
            stored = self._cast_stored_value(default)

        value: VT = self._cast_read_value(stored)
        # The casts above ran with the key still missing and can have
        # stored it in the meantime. What is there now wins.
        won: typing.Any = super().setdefault(key, stored)
        if won is not stored:
            value = self._cast_read_value(won)

        return value

    def _setdefault_through_base(self, key: typing.Any, default: object) -> VT:
        """
        Looks up and stores a default with the storage methods of a base.

        The base gets `__contains__`, `__setitem__` and `__getitem__` with
        the cast key, as in 4.2.2. The casts of the default run before the
        store, as on the path of `dict` itself, and a cast that stored the
        key in the meantime is seen by asking the base again, so that what
        it stored stays. What the base reads back is returned.

        Args:
            key (typing.Any): The cast key.
            default (object): The value to store when the key is missing.

        Returns:
            VT: The value under the key, as indexing returns it.
        """
        parent: typing.Any = super()
        if parent.__contains__(key):
            found: VT = self._cast_read_value(parent.__getitem__(key))
            return found

        stored: typing.Any = default
        if default is not None:
            stored = self._cast_stored_value(default)

        value: VT = self._cast_read_value(stored)
        if not parent.__contains__(key):
            parent.__setitem__(key, stored)

        read: typing.Any = parent.__getitem__(key)
        if read is not stored:
            value = self._cast_read_value(read)

        return value

    def _cast_stored_value(self, value: typing.Any) -> typing.Any:
        """
        Casts a value on its way into the dictionary.

        The base class stores values as they are. A subclass that casts when
        it stores a value overrides this method.

        Args:
            value (typing.Any): The value to store.

        Returns:
            typing.Any: The value as it is stored.
        """
        return value

    def _cast_read_value(self, value: typing.Any) -> typing.Any:
        """
        Casts a stored value on its way out of the dictionary.

        The base class returns values as they are stored. A subclass that
        casts when a value is read overrides this method.

        Args:
            value (typing.Any): The value as it is stored.

        Returns:
            typing.Any: The value as a read returns it.
        """
        return value

    def _cast_items(self) -> dict[KT, VT]:
        """
        Returns the items as a read returns them, in a plain dictionary.

        The base class returns the items as they are stored. They are read
        from the storage of `dict`, see `_take_stored`, and never through
        `copy`, `__iter__` or `__getitem__`, which a subclass can override.

        A subclass that casts when a value is read overrides this method
        together with `_cast_read_value`.

        Returns:
            dict[KT, VT]: A new dictionary with the keys and the values that
                a read returns.
        """
        items: dict[KT, VT] = {}
        _take_stored(items, self)
        return items

    def _comparable(self) -> dict[KT, VT]:
        """
        Returns the dictionary that `==` compares for this one.

        The base class stores the values that a read returns, so it is
        compared itself. A subclass that casts when a value is read
        overrides this method.

        Returns:
            dict[KT, VT]: This dictionary.
        """
        return self

    def _copy_raw(self) -> 'typing_extensions.Self':
        """
        Creates a dictionary of the same class with the same stored items.

        Neither `__init__` nor the pickle hooks run, which a subclass can
        override. The copy gets the instance attributes, the casts among
        them, and the items as they are stored, see `_take_stored`.

        Returns:
            typing_extensions.Self: The new dictionary.
        """
        base: type[dict[KT, VT]] = dict
        allocate: typing.Any = base.__new__
        result: typing_extensions.Self = allocate(type(self))
        _copy_attributes(self, result)
        _take_stored(result, self)
        return result

    def _has_casts_of(self, other: object) -> bool:
        """
        Tells whether another dictionary stores its items like this one.

        Args:
            other (object): The dictionary to compare with.

        Returns:
            bool: True for the same class with the identical cast objects.
        """
        if type(other) is not type(self):
            return False

        same: typing_extensions.Self = typing.cast(
            'typing_extensions.Self', other
        )
        return (
            same._key_cast is self._key_cast
            and same._value_cast is self._value_cast
        )

    def copy(self) -> 'typing_extensions.Self':
        """
        Returns a shallow copy that is a casted dictionary as well.

        The copy has the class, the casts and the other instance attributes
        of this dictionary. The stored items are taken over as they are and
        are not cast again. The keys are not hashed again either, unless a
        subclass has an `__iter__` of its own: its items are read and
        stored one by one, which calls the `__hash__` of every key.

        A dict base after this class with a `copy` of its own makes the
        copy, as in 4.2.2, and what it returns is returned as it is.

        Returns:
            typing_extensions.Self: The copy.
        """
        kind: type[CastedDictBase[KT, VT]] = type(self)
        own: types.MappingProxyType[str, object] | None = None
        if kind is CastedDict:
            own = _CASTED_DICT_NAMESPACE
        elif kind is LazyCastedDict:
            own = _LAZY_CASTED_DICT_NAMESPACE

        if (
            own is not None
            and '__iter__' not in own
            and '__iter__' not in _CASTED_DICT_BASE_NAMESPACE
        ):
            # `_copy_raw` for the exact classes, which have no `copy` of a
            # base and no slots, and keep their instance dictionary in the
            # descriptor of `CastedDictBase`. Their storage is copied by
            # `dict.update`, see `_take_stored`, as long as no `__iter__`
            # was given to them, which the live namespaces show.
            exact: typing.Any = _DICT_NEW(kind)
            _CASTED_DICT_DICT.__get__(exact).update(
                _CASTED_DICT_DICT.__get__(self)
            )
            _DICT_UPDATE(exact, self)
            result: typing_extensions.Self = exact
            return result

        if 'copy' in kind._cooperative:
            parent: typing.Any = super()
            copied: typing_extensions.Self = parent.copy()
            return copied

        return self._copy_raw()

    @typing.overload
    def __or__(self, other: dict[KT, VT], /) -> 'typing_extensions.Self':
        """Overload: merging the same types keeps the class."""

    @typing.overload
    def __or__(self, other: dict[_T1, _T2], /) -> dict[KT | _T1, VT | _T2]:
        """Overload: merging other types widens the key and value types."""

    def __or__(self, other: typing.Any, /) -> typing.Any:
        """
        Returns a copy of this dictionary updated with another one.

        The result is `copy()` followed by `update(other)`, so the entries
        of `other` win and go through the casts once. The items of a
        dictionary of the same class with the identical casts are already
        cast and are taken over as they are stored.

        Args:
            other (dict[typing.Any, typing.Any]): The dictionary to merge in.

        Returns:
            typing_extensions.Self: The merged dictionary, or NotImplemented
                when `other` is not a `dict`. A dict base after this class
                with an `__or__` of its own merges instead, as in 4.2.2,
                and what it returns is returned as it is.
        """
        if '__or__' in type(self)._cooperative:
            return super().__or__(other)

        if not isinstance(other, dict):
            return NotImplemented

        merged: dict[object, object] = typing.cast(
            'dict[object, object]', other
        )
        result: CastedDictBase[KT, VT] = self._copy_raw()
        if self._has_casts_of(merged):
            _take_stored(result, merged)
        else:
            result.update(merged)

        return result

    @typing.overload
    def __ror__(self, other: dict[KT, VT], /) -> dict[KT, VT]:
        """Overload: merging into the same types keeps them."""

    @typing.overload
    def __ror__(self, other: dict[_T1, _T2], /) -> dict[KT | _T1, VT | _T2]:
        """Overload: merging into other types widens the result."""

    def __ror__(self, other: typing.Any, /) -> typing.Any:
        """
        Returns a plain dictionary of `other` updated with this one.

        The items of this dictionary are added as a read returns them.

        Args:
            other (dict[typing.Any, typing.Any]): The dictionary on the left
                of the `|`.

        Returns:
            dict[typing.Any, typing.Any]: The merged plain dictionary, or
                NotImplemented when `other` is not a `dict`. A dict base
                after this class with an `__ror__` of its own merges
                instead, as in 4.2.2, and what it returns is returned as it
                is.
        """
        if '__ror__' in type(self)._cooperative:
            return super().__ror__(other)

        if not isinstance(other, dict):
            return NotImplemented

        result: dict[typing.Any, typing.Any] = {}
        result.update(typing.cast('dict[object, object]', other))
        result.update(self._cast_items())
        return result

    def __eq__(self, other: object) -> bool:
        """
        Compares the items as a read returns them with another mapping.

        A dictionary that stores the values that a read returns, such as a
        `CastedDict`, is compared by the comparison of `dict` itself, as in
        4.2.2. On CPython that looks the stored entries up by the hashes
        they were stored with. A dictionary that casts when a value is read
        casts every value for the comparison, see `_comparable`, so the
        error of a value cast that refuses a stored value is raised here as
        it is by a read. The cast items are compared with a `dict` by the
        comparison of `dict` as well, so the `__eq__` of a `dict` subclass
        on the right does not decide a comparison that came here. A mapping
        that is no `dict` compares the cast items itself.

        The interpreter calls this method only when the comparison reaches
        it. For `other == d` it tries the `__eq__` of `other` first, unless
        the class of `d` is a subclass of the class of `other`. A plain
        `dict` on the left therefore comes here, while a `dict` subclass
        such as `collections.OrderedDict` compares the stored values of a
        `LazyCastedDict` itself: with `d` holding `'1': '10'` for
        `LazyCastedDict(int, int)`, `d == OrderedDict({1: 10})` is True
        and `OrderedDict({1: 10}) == d` is False.

        A dictionary that is compared with itself is read once and that
        one result is compared with itself. A cast can return a new object
        for every read, and two of those do not have to be equal: the two
        NaN values that `float` returns for `'nan'` are not. The values of
        one read are the same objects, which `dict` takes for equal, so a
        dictionary equals itself as a `dict` does.

        Args:
            other (object): The mapping to compare with.

        A dict base after this class with an `__eq__` of its own compares
        instead, as in 4.2.2, and what it returns is returned as it is.

        Returns:
            bool: True if both hold the same keys and values, False if not,
                and NotImplemented when `other` is not a mapping.
        """
        kind: type[CastedDictBase[KT, VT]] = type(self)
        other_kind: type[typing.Any] = type(other)
        if other_kind is dict:
            # The exact classes with a plain `dict`, as `_equals` compares
            # them.
            if kind is CastedDict:
                same: bool = _DICT_EQ(self, other)
                return same

            if kind is LazyCastedDict:
                lazy: typing.Any = self
                cast: bool = _DICT_EQ(lazy._cast_items(), other)
                return cast

        cooperative: frozenset[str] = kind._cooperative
        if cooperative and '__eq__' in cooperative:
            return super().__eq__(other)

        equal: bool = self._equals(other)
        return equal

    def _equals(self, other: object) -> typing.Any:
        """
        Compares the items as a read returns them, see `__eq__`.

        Args:
            other (object): The mapping to compare with.

        Returns:
            typing.Any: True if both hold the same keys and values, False
                if not, and NotImplemented when `other` is not a mapping.
        """
        kind: type[CastedDictBase[KT, VT]] = type(self)
        if type(other) is dict:
            # As below, for the exact classes and a plain `dict`.
            if kind is CastedDict:
                return _DICT_EQ(self, other)

            if kind is LazyCastedDict:
                lazy: typing.Any = self
                return _DICT_EQ(lazy._cast_items(), other)

        if not isinstance(other, collections.abc.Mapping):
            return NotImplemented

        mine: dict[KT, VT] = self._comparable()
        theirs: object = typing.cast(object, other)
        if other is self:
            theirs = mine
        elif isinstance(other, CastedDictBase):
            casted: CastedDictBase[object, object] = typing.cast(
                'CastedDictBase[object, object]', other
            )
            theirs = casted._comparable()

        # Compared by `dict` itself, so the `__eq__` of a `dict` subclass on
        # the right does not take over a comparison that came here. It
        # returns NotImplemented for a mapping that is no `dict`.
        equal: typing.Any = _DICT_EQ(mine, theirs)
        if equal is NotImplemented and mine is not self:
            # The cast items, compared by that mapping.
            return mine == theirs

        # For the stored entries that leaves the comparison to the mapping,
        # as in 4.2.2.
        return typing.cast(bool, equal)

    def __ne__(self, other: object) -> bool:
        """
        Checks inequality as the opposite of `__eq__`.

        `dict` has its own `__ne__`, which compares the stored values. The
        `__eq__` is the one of the class, so a subclass that overrides it
        changes `!=` as well, where 4.2.2 compared the stored values.

        Args:
            other (object): The mapping to compare with.

        A dict base after this class with an `__ne__` of its own answers
        instead, as in 4.2.2, and what it returns is returned as it is. The
        `__eq__` of such a base is not asked, as 4.2.2 did not ask it.

        Returns:
            bool: False if the mappings are equal, True if not, and
                NotImplemented when `other` is not a mapping.
        """
        kind: type[CastedDictBase[KT, VT]] = type(self)
        cooperative: frozenset[str] = kind._cooperative
        if cooperative and '__ne__' in cooperative:
            return super().__ne__(other)

        equal: typing.Any
        if _CLASS_ATTRIBUTE(kind, '__eq__') is _BASE_EQ:
            equal = self._equals(other)
        else:
            equal = self.__eq__(other)
        if equal is NotImplemented:
            return NotImplemented

        return not equal

    def __ior__(  # type: ignore[override, misc]
        self, other: DictUpdateArgs[typing.Any, typing.Any]
    ) -> 'typing_extensions.Self':
        """
        Updates the dictionary in place through the casts, see `update`.

        Args:
            other (DictUpdateArgs[typing.Any, typing.Any]): The items to
                merge into the dictionary.

        Returns:
            typing_extensions.Self: The dictionary itself.
        """
        self.update(other)
        return self

    def __setitem__(self, key: typing.Any, value: typing.Any) -> None:
        """
        Sets the item in the dictionary, casting the key if a key cast
        callable is provided.

        Args:
            key (typing.Any): The key to set in the dictionary.
            value (typing.Any): The value to set in the dictionary.
        """
        if self._key_cast is not None:
            key = self._key_cast(key)

        return super().__setitem__(key, value)

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """
        Describes the dictionary for `pickle` and `copy` with its raw items.

        By default the items are restored through `__setitem__`. `pickle`
        does that before the casts are back and `copy` does it after, which
        casts every value a second time. The items travel inside the state
        to avoid both.

        The default description is returned unchanged where it already
        works or where other code relies on its form, see the comment below,
        and so is the description of a dict base after this class with a
        `__reduce__` or `__reduce_ex__` of its own.

        Args:
            protocol (typing.SupportsIndex): The pickle protocol.

        Returns:
            typing.Any: The default description, with the items moved into
                the state for protocol 2 and up.
        """
        reduced: typing.Any = super().__reduce_ex__(protocol)
        cooperative: frozenset[str] = type(self)._cooperative
        if '__reduce_ex__' in cooperative or '__reduce__' in cooperative:
            # A reducer of a dict base after this class describes the
            # dictionary itself, and its description is returned as it is.
            return reduced

        if (
            operator.index(protocol) < 2
            or len(self) == 0
            or type(self).__reduce__ is not object.__reduce__
            or type(self).__reduce_ex__ is not _BASE_REDUCE_EX
            or type(self).__setstate__ is not _BASE_SETSTATE
        ):
            # Protocol 0 and 1 restore the items through `dict` itself and
            # an empty dictionary has none. A subclass with its own
            # `__reduce__` describes itself. One with its own `__reduce_ex__`
            # or `__setstate__` expects the default state and items.
            return reduced

        state: tuple[str, typing.Any, dict[KT, VT]] = (
            _CASTED_DICT_STATE,
            reduced[2],
            super().copy(),
        )
        return reduced[0], reduced[1], state, None, None

    def __setstate__(self, state: object) -> None:
        """
        Restores the attributes and the raw items without casting them.

        Args:
            state (object): The state from `__reduce_ex__`, or the default
                state for a pickle that already restored its items.
        """
        parts: tuple[object, ...] = ()
        # By its type, as `isinstance` would read a `__class__` attribute.
        if _is_subclass(type(state), tuple):
            parts = typing.cast('tuple[object, ...]', state)

        # A mixin after this class can have a `__setstate__` of its own.
        inherited: typing.Any = getattr(super(), '__setstate__', None)
        if len(parts) == 3 and parts[0] == _CASTED_DICT_STATE:
            _restore_attributes(self, parts[1], inherited)
            super().update(typing.cast('dict[KT, VT]', parts[2]))
        else:
            _restore_attributes(self, state, inherited)


#: The namespace of `CastedDictBase`, a live view, for `_copy_raw`.
_CASTED_DICT_BASE_NAMESPACE: types.MappingProxyType[str, object] = (
    _CLASS_NAMESPACE.__get__(CastedDictBase, type)
)
#: The descriptor of the instance dictionary of the exact classes
#: `CastedDict` and `LazyCastedDict`, which neither define, see `_copy_raw`.
_CASTED_DICT_DICT: typing.Any = _CASTED_DICT_BASE_NAMESPACE['__dict__']
#: The comparison of `CastedDictBase`, which `__ne__` bypasses for a
#: class that keeps it, so that the `__eq__` of a base is not asked.
_BASE_EQ: collections.abc.Callable[..., typing.Any] = vars(CastedDictBase)[
    '__eq__'
]
#: The `__setstate__` that understands the state of
#: `CastedDictBase.__reduce_ex__`. A subclass that replaces it gets the default
#: state.
# Both are taken from the class dictionary. `CastedDictBase[...].__reduce_ex__`
# would be the method of the generic alias itself.
_BASE_SETSTATE: collections.abc.Callable[..., None] = vars(CastedDictBase)[
    '__setstate__'
]
#: The `__reduce_ex__` that writes that state. A subclass that replaces it
#: gets the default description to build on.
_BASE_REDUCE_EX: collections.abc.Callable[..., typing.Any] = vars(
    CastedDictBase
)['__reduce_ex__']


class CastedDict(CastedDictBase[KT, VT]):
    """
    Custom dictionary that casts keys and values to the specified types.

    Note that you can specify the types for mypy and type hinting with:
    CastedDict[int, int](int, int)

    >>> d: CastedDict[int, int] = CastedDict(int, int)
    >>> d[1] = 2
    >>> d['3'] = '4'
    >>> d.update({'5': '6'})
    >>> d.update([('7', '8')])
    >>> d
    {1: 2, 3: 4, 5: 6, 7: 8}
    >>> list(d.keys())
    [1, 3, 5, 7]
    >>> list(d)
    [1, 3, 5, 7]
    >>> list(d.values())
    [2, 4, 6, 8]
    >>> list(d.items())
    [(1, 2), (3, 4), (5, 6), (7, 8)]
    >>> d[3]
    4

    # Casts are optional and can be disabled by passing None as the cast
    >>> d = CastedDict()
    >>> d[1] = 2
    >>> d['3'] = '4'
    >>> d.update({'5': '6'})
    >>> d.update([('7', '8')])
    >>> d
    {1: 2, '3': '4', '5': '6', '7': '8'}
    """

    def __setitem__(self, key: typing.Any, value: typing.Any) -> None:
        """Cast ``value`` (if a value cast is set) and store it under ``key``.

        The key itself is cast by ``CastedDictBase.__setitem__`` when a key
        cast is configured.
        """
        super().__setitem__(key, self._cast_stored_value(value))

    def _cast_stored_value(self, value: typing.Any) -> typing.Any:
        """
        Casts a value on its way into the dictionary.

        Args:
            value (typing.Any): The value to store.

        Returns:
            typing.Any: The value, cast when a value cast is set.
        """
        if self._value_cast is not None:
            value = self._value_cast(value)

        return value


class LazyCastedDict(CastedDictBase[KT, VT]):
    """
    Custom dictionary that casts keys and lazily casts values to the specified
    types. Note that the values are cast only when they are accessed and
    are not cached between executions.

    Every read through the dictionary returns the cast value: indexing,
    `get`, `pop`, `popitem`, `setdefault`, `values`, `items` and `==`. `in`,
    `del`, `pop` and `get` cast the key first, as indexing does. A key that
    the key cast rejects with a `TypeError`, a `ValueError` or an
    `ArithmeticError` is missing for them, and it is never looked up as it
    is. `copy()` and `d | other` keep the values as they are stored.

    `dict(d)` copies the storage on the fast path that the interpreter has
    for a `dict`, so it holds the values as they are stored. That path is
    only taken for a class that keeps the `__iter__` of `dict`. A subclass
    that overrides `__iter__` is read through `keys()` and `__getitem__`
    instead. That casts every value, and it casts every stored key a second
    time, which can raise `KeyError` when the key cast does not return a
    stored key unchanged. `dict.items(d)` gives the stored pairs of any
    subclass.

    Note that you can specify the types for mypy and type hinting with:
    LazyCastedDict[int, int](int, int)

    >>> d: LazyCastedDict[int, int] = LazyCastedDict(int, int)
    >>> d[1] = 2
    >>> d['3'] = '4'
    >>> d.update({'5': '6'})
    >>> d.update([('7', '8')])
    >>> d
    {1: 2, 3: '4', 5: '6', 7: '8'}
    >>> list(d.keys())
    [1, 3, 5, 7]
    >>> list(d)
    [1, 3, 5, 7]
    >>> list(d.values())
    [2, 4, 6, 8]
    >>> list(d.items())
    [(1, 2), (3, 4), (5, 6), (7, 8)]
    >>> d[3]
    4
    >>> d.get('3')
    4
    >>> '3' in d
    True
    >>> d.pop('3')
    4
    >>> d == {1: 2, 5: 6, 7: 8}
    True

    # Casts are optional and can be disabled by passing None as the cast
    >>> d = LazyCastedDict()
    >>> d[1] = 2
    >>> d['3'] = '4'
    >>> d.update({'5': '6'})
    >>> d.update([('7', '8')])
    >>> d
    {1: 2, '3': '4', '5': '6', '7': '8'}
    >>> list(d.keys())
    [1, '3', '5', '7']
    >>> list(d.values())
    [2, '4', '6', '8']

    >>> list(d.items())
    [(1, 2), ('3', '4'), ('5', '6'), ('7', '8')]
    >>> d['3']
    '4'

    A stored `None` is read back as `None` and never reaches the value
    cast, so that `setdefault(key)` leaves a value that every read accepts:

    >>> d = LazyCastedDict(int, int)
    >>> d.setdefault('1')
    >>> d[1] is None
    True
    >>> list(d.values())
    [None]
    """

    def __setitem__(self, key: typing.Any, value: typing.Any) -> None:
        """
        Sets the item in the dictionary, casting the key if a key cast
        callable is provided. The value is stored as it is.

        Args:
            key (typing.Any): The key to set in the dictionary.
            value (typing.Any): The value to set in the dictionary.
        """
        # The base class casts the key. Casting it here as well would cast
        # it twice.
        super().__setitem__(key, value)

    def __getitem__(self, key: typing.Any) -> VT:
        """
        Gets the item from the dictionary, casting the value if a value cast
        callable is provided. A stored `None` is returned as it is.

        Args:
            key (typing.Any): The key to get from the dictionary.

        Returns:
            VT: The value from the dictionary.
        """
        if type(self) is LazyCastedDict:
            if self._key_cast is not None:
                key = self._key_cast(key)

            # The key cast can change the class of the dictionary, so the
            # class is checked again where the general path binds
            # `_cast_read_value` and resolves `super()`: after the key cast
            # and before the lookup.
            if type(self) is LazyCastedDict:
                # `super()` would reach the method of `dict` itself, so the
                # item is read there directly and cast as `_cast_read_value`
                # does. The casts are read from the attributes for each call
                # and never kept in a local, so a cast is released when its
                # call returns, as on the general path.
                stored: typing.Any = _DICT_GETITEM(self, key)
                read: VT = stored
                if stored is not None and self._value_cast is not None:
                    read = self._value_cast(stored)

                return read
        elif self._key_cast is not None:
            # A read that started on a subclass stays on the general path,
            # also when the key cast makes the dictionary a
            # `LazyCastedDict`, as its instance can carry a
            # `_cast_read_value` of its own.
            key = self._key_cast(key)

        value: VT = self._cast_read_value(super().__getitem__(key))
        return value

    def _cast_read_value(self, value: typing.Any) -> typing.Any:
        """
        Casts a stored value on its way out of the dictionary.

        A stored `None` is returned as it is. `setdefault(key)` stores it
        without a cast, and most value casts would raise for it.

        Args:
            value (typing.Any): The value as it is stored.

        Returns:
            typing.Any: The value, cast when a value cast is set and the
                value is not None.
        """
        if value is not None and self._value_cast is not None:
            value = self._value_cast(value)

        return value

    def _cast_items(self) -> dict[KT, VT]:
        """
        Returns the items with their cast values, in a plain dictionary.

        Returns:
            dict[KT, VT]: A new dictionary with the stored keys and the
                values that a read returns.
        """
        if type(self) is LazyCastedDict:
            # As `_cast_read_value` does, without a method call per item.
            cast: typing.Any = self._value_cast
            if cast is None:
                plain: dict[KT, VT] = _DICT_COPY(self)
                return plain

            casted: dict[KT, VT] = typing.cast(
                'dict[KT, VT]',
                {
                    key: value if value is None else cast(value)
                    for key, value in _DICT_ITEMS(self)
                },
            )
            return casted

        stored: collections.abc.ItemsView[KT, typing.Any] = super().items()
        return {key: self._cast_read_value(value) for key, value in stored}

    def _comparable(self) -> dict[KT, VT]:
        """
        Returns the items with their cast values for `==`, see
        `_cast_items`.

        Returns:
            dict[KT, VT]: A new dictionary with the stored keys and the
                values that a read returns.
        """
        return self._cast_items()

    def _cast_lookup_key(self, key: typing.Any) -> typing.Any:
        """
        Casts a key that is looked up and not stored.

        A key that the key cast rejects is missing. It is not looked up as
        it is: the key cast decides what a key of this dictionary is, and
        a cast can reject the very key it produced, as `int(key, 10)` does
        for an integer.

        Args:
            key (typing.Any): The key to look up, before casting.

        Returns:
            typing.Any: The cast key, the key itself when there is no key
                cast, or `_MISSING` when the cast rejects the key.
        """
        if self._key_cast is None:
            return key

        try:
            return self._key_cast(key)
        except (TypeError, ValueError, ArithmeticError):
            return _MISSING

    def __contains__(self, key: object) -> bool:
        """
        Checks for a key, casting it if a key cast callable is provided.

        Args:
            key (object): The key to look up, before casting.

        Returns:
            bool: True if the cast key is in the dictionary. False as well
                for a key that the key cast rejects.
        """
        lookup: typing.Any
        if type(self) is LazyCastedDict:
            # `super()` would reach the method of `dict` itself, so the key
            # is cast here as `_cast_lookup_key` does and looked up in
            # `dict` directly. `int` and `str` return an equal key of the
            # same hash for a key of their own exact type, so the cast is
            # not called for one. The key cast is not kept in a local, so
            # it is released when its call returns, as in `__getitem__`.
            kind: type = type(key)
            if kind is self._key_cast and (kind is int or kind is str):
                found: bool = _DICT_CONTAINS(self, key)
                return found

            lookup = key
            if self._key_cast is not None:
                try:
                    lookup = self._key_cast(key)
                except (TypeError, ValueError, ArithmeticError):
                    return False

            # `_cast_lookup_key` answers `_MISSING` for a rejected key, so
            # that object is missing whichever way it arrives.
            if lookup is _MISSING:
                return False

            # The key cast can change the class of the dictionary, and the
            # general path resolves `super()` after it.
            if type(self) is LazyCastedDict:
                contained: bool = _DICT_CONTAINS(self, lookup)
                return contained

            return super().__contains__(lookup)

        lookup = self._cast_lookup_key(key)
        return lookup is not _MISSING and super().__contains__(lookup)

    def __delitem__(self, key: typing.Any) -> None:
        """
        Deletes an item, casting the key if a key cast callable is provided.

        Args:
            key (typing.Any): The key to delete, before casting.

        The item is removed by a single `dict.pop`, which hashes the cast
        key once, as the deletion of a `dict` does.

        Raises:
            KeyError: If the cast key is not in the dictionary or the key
                cast rejects the key. The error names the key as it was
                given.
        """
        lookup: typing.Any
        if type(self) is LazyCastedDict:
            # As `_cast_lookup_key` does, without the call.
            lookup = key
            if self._key_cast is not None:
                try:
                    lookup = self._key_cast(key)
                except (TypeError, ValueError, ArithmeticError):
                    lookup = _MISSING
        else:
            lookup = self._cast_lookup_key(key)

        removed: typing.Any = _MISSING
        if lookup is not _MISSING:
            removed = _DICT_POP(self, lookup, _MISSING)

        if removed is _MISSING:
            raise KeyError(key)

    @typing.overload
    def pop(self, key: typing.Any, /) -> VT:
        """Remove a key and return its cast value."""

    @typing.overload
    def pop(self, key: typing.Any, default: VT, /) -> VT:
        """Remove a key and return its cast value or a default."""

    @typing.overload
    def pop(self, key: typing.Any, default: GD, /) -> VT | GD:
        """Remove a key and return its cast value or any default."""

    def pop(
        self, key: typing.Any, default: typing.Any = _MISSING, /
    ) -> typing.Any:
        """
        Removes a key and returns its value, cast like an indexed read.

        The item is removed by a single `dict.pop` first, which hashes the
        cast key once, as `dict.pop` does in 4.2.2, and its value is cast
        after that. The value cast therefore runs while the item is out of
        the dictionary, and what the cast stores in the dictionary stays.

        A value cast that raises puts the item back with `dict.setdefault`
        and passes its error on. The item is then the last one, under the
        key that `pop` was given after the key cast, which can be another
        object than the key it was stored under. A value that the cast
        stored under the same key itself stays instead. Putting the item
        back hashes the key, so a key whose `__hash__` raises at that point
        is lost: a `dict` cannot store an item without hashing its key. The
        error of the cast is raised all the same, with the error of the
        `__hash__` as its context.

        Args:
            key (typing.Any): The key to remove, before casting.
            default (typing.Any, optional): Returned as it is when the key
                is missing or the key cast rejects it.

        Returns:
            typing.Any: The cast value, or the default for a missing key.

        Raises:
            KeyError: If the key is missing or rejected and no default is
                given. The error names the key as it was given.
        """
        lookup: typing.Any
        if type(self) is LazyCastedDict:
            # As `_cast_lookup_key` does, without the call.
            lookup = key
            if self._key_cast is not None:
                try:
                    lookup = self._key_cast(key)
                except (TypeError, ValueError, ArithmeticError):
                    lookup = _MISSING
        else:
            lookup = self._cast_lookup_key(key)

        stored: typing.Any = _MISSING
        if lookup is not _MISSING:
            stored = _DICT_POP(self, lookup, _MISSING)

        if stored is _MISSING:
            if default is _MISSING:
                raise KeyError(key)

            return default

        try:
            value: VT
            if type(self) is LazyCastedDict:
                # As `_cast_read_value` does, resolved after the removal as
                # there.
                value = stored
                if stored is not None and self._value_cast is not None:
                    value = self._value_cast(stored)
            else:
                value = self._cast_read_value(stored)
        except BaseException as error:
            # A value that the cast stored under the key wins. Put back by
            # a function of its own, so that the names of this method are
            # no closure cells.
            _store_again(self, lookup, stored, error)
            raise

        return value

    def popitem(self) -> tuple[KT, VT]:
        """
        Removes the last item and returns it with its cast value.

        The item is removed by `dict.popitem` first, as in 4.2.2, which
        does not hash the key, and its value is cast after that. The value
        cast therefore runs while the item is out of the dictionary, and
        what the cast stores in the dictionary stays.

        A value cast that raises puts the item back with `dict.setdefault`
        and passes its error on. The item is then the last one again, after
        any entry that the cast added. A value that the cast stored under
        the same key itself stays instead. Putting the item back hashes the
        key, so a key whose `__hash__` raises at that point is lost: a `dict`
        cannot store an item without hashing its key. The error of the cast
        is raised all the same, with the error of the `__hash__` as its
        context.

        Returns:
            tuple[KT, VT]: The key and the cast value of the last item.

        Raises:
            KeyError: If the dictionary is empty.
        """
        base: type[dict[typing.Any, typing.Any]] = dict
        key: KT
        stored: typing.Any
        key, stored = base.popitem(self)
        try:
            value: VT = self._cast_read_value(stored)
        except BaseException as error:
            # A value that the cast stored under the key wins.
            _put_back(error, lambda: base.setdefault(self, key, stored))
            raise

        return key, value

    @typing.overload
    def get(self, key: typing.Any, default: None = None, /) -> VT | None:
        """Return a cast value or ``None`` when the key is absent."""

    @typing.overload
    def get(self, key: typing.Any, default: VT, /) -> VT:
        """Return a cast value or a default of the same type."""

    @typing.overload
    def get(self, key: typing.Any, default: GD, /) -> VT | GD:
        """Return a cast value or an arbitrary default unchanged."""

    def get(
        self, key: typing.Any, default: typing.Any = None, /
    ) -> typing.Any:
        """Read a lazily cast value, returning ``default`` for missing keys.

        Value conversion errors propagate just as they do for indexed reads.
        A key that the key cast rejects is missing and is not looked up as
        it is. A missing default is not converted or stored, and
        ``__missing__`` is not called, as with ``dict.get``. A stored ``None``
        is returned as it is.
        """
        lookup: typing.Any
        if type(self) is LazyCastedDict:
            # As `_cast_lookup_key` and `_cast_read_value` do, without the
            # method calls. `super()` reaches `dict` itself.
            lookup = key
            if self._key_cast is not None:
                try:
                    lookup = self._key_cast(key)
                except (TypeError, ValueError, ArithmeticError):
                    return default

            # The marker is missing as a key of its own as well.
            if lookup is _MISSING:
                return default

            # The key cast and the hash of the key can change the class,
            # and the general path resolves `super()` after the first and
            # `_cast_read_value` after the second, see `__getitem__`.
            if type(self) is LazyCastedDict:
                found: typing.Any = _DICT_GET(self, lookup, _MISSING)
                if found is _MISSING:
                    return default

                if type(self) is LazyCastedDict:
                    if found is not None and self._value_cast is not None:
                        return self._value_cast(found)

                    return found

                return self._cast_read_value(found)
        else:
            lookup = self._cast_lookup_key(key)
            if lookup is _MISSING:
                return default

        return self._get_cast_key(lookup, default)

    def _get_cast_key(
        self, lookup: typing.Any, default: typing.Any
    ) -> typing.Any:
        """
        Reads a value by a key that is cast, for the general path of `get`.

        Args:
            lookup (typing.Any): The key as the key cast returned it.
            default (typing.Any): The result for a missing key.

        Returns:
            typing.Any: The cast value, or `default` when it is missing.
        """
        value: typing.Any = super().get(lookup, _MISSING)
        if value is _MISSING:
            return default

        return self._cast_read_value(value)

    def items(  # type: ignore[override]
        self,
    ) -> collections.abc.Generator[tuple[KT, VT], None, None]:
        """
        Returns a generator of the dictionary's items, casting the values if a
        value cast callable is provided. A stored `None` is not cast.

        Yields:
            Generator[tuple[KT, VT], None, None]: A generator of
                the dictionary's items.
        """
        if self._value_cast is None:
            yield from super().items()
            return

        if type(self) is not LazyCastedDict:
            for key, value in super().items():
                yield key, self._cast_read_value(value)

            return

        # On the class itself each value is cast as `_cast_read_value`
        # does, without a method call per item. The class is checked per
        # item, where the general path resolves `_cast_read_value`, because
        # a cast or the consumer can change it between items. The cast
        # result is yielded as it comes, and neither it nor the value cast
        # is kept in a local across the `yield`, as on the general path.
        for key, value in super().items():
            if type(self) is not LazyCastedDict:
                yield key, self._cast_read_value(value)
            elif value is not None and self._value_cast is not None:
                yield key, self._value_cast(value)
            else:
                yield key, value

    def values(self) -> collections.abc.Generator[VT, None, None]:  # type: ignore[override]
        """
        Returns a generator of the dictionary's values, casting the values if a
        value cast callable is provided. A stored `None` is not cast.

        Yields:
            Generator[VT, None, None]: A generator of the dictionary's
                values.
        """
        if self._value_cast is None:
            yield from super().values()
            return

        if type(self) is not LazyCastedDict:
            for value in super().values():
                yield self._cast_read_value(value)

            return

        # As in `items`, with the class checked per item.
        for value in super().values():
            if type(self) is not LazyCastedDict:
                yield self._cast_read_value(value)
            elif value is not None and self._value_cast is not None:
                yield self._value_cast(value)
            else:
                yield value


#: The writes of `UniqueList` that a list base after it can take over.
_COOPERATIVE_WRITES: frozenset[str] = frozenset(
    (
        '__new__',
        '__init__',
        '__setitem__',
        '__delitem__',
        'append',
        'insert',
        'pop',
        'remove',
        'clear',
        'sort',
        'reverse',
        '__reduce__',
        '__reduce_ex__',
    )
)


class UniqueList(list[HT]):
    """
    A list that only allows unique values. Duplicate values are ignored by
    default, but can be configured to raise an exception instead.

    `on_duplicate` is either `'ignore'` or `'raise'`. Any other value raises
    `ValueError`, when the list is created or, for a value that a subclass
    sets on the class, when the list reads it.

    The list and the membership follow each other in an order that
    depends on the write:

    - An addition, `insert` and `append`, writes the list first and the
      membership after it, so a list base after this class that refuses
      the write leaves the membership as it was. The value enters the
      membership with `set.add`. When that raises, the write of the list
      is taken back by position, which hashes and compares nothing, and
      the error is raised. `extend` and `+=` append one value after the
      other.
    - A removal, `pop`, `del` with an index or a slice and `remove`,
      writes the list first and then hashes the removed items, once each,
      to take them out of the membership, as in 4.2.2. It succeeds
      whatever the membership does: when taking the items out raises or
      does not find them, the membership is built again from the items
      the list keeps, and when that raises as well the removed items are
      put back, see `_released`. No `Exception` of that step reaches the
      caller. An interruption that is not an `Exception`, such as
      `KeyboardInterrupt`, from the `__hash__` of a removed item reaches
      the caller after the item has left the list, once the membership is
      settled.
    - An item assignment changes the membership before the list: the new
      value enters it, the old item leaves it by the hash it had before,
      and only then is the list written, so it takes constant time. When a
      step raises, the steps before it are taken back and the first error
      is raised. When every way back raises as well, the new value stays a
      member that the list does not store, an accepted limit.
    - A slice assignment builds the new membership before the list is
      written and installs it after.
    - `sort` lets an empty set stand in for the membership while the list
      is sorted, as the list is empty then, and puts the membership back
      when the sort ends.

    A list base after this class, a mixin between it and `list`, that
    defines the method of a write gets that write through `super()`, as
    in 4.2.2. It can write other items or positions than it was asked to,
    or write and then raise, so the membership follows what really left
    and entered the list, compared by identity, on both exits. When that
    fails the list and the membership of before the write are put back
    and the error is raised, see `_through_base`. A removal through such
    a base keeps what the base did, as a removal does without one. This
    holds for `__init__`, `append`, `insert`, `pop`, `remove`, `clear`,
    `reverse`, `sort`, item and slice assignment and deletion. A `pop` of
    such a base decides which item leaves and what `pop` returns. `sort`
    hands the base the positional and keyword arguments of the caller
    unchanged. A write by index or slice and `pop` hand it the index or
    the slice as the caller gave it, and `remove` the value, as in 4.2.2.

    This covers a write of such a base that runs another compound write,
    `__setstate__` or `__init__` of the same list from inside it as well:
    when the membership cannot follow that nested write, it is put back,
    and so is the write around it, whole, see `_put_back`. A
    `__setstate__` of such a base is a write of its own: when a write
    that it runs is put back, so is the whole restore. A base that
    catches the error of the nested write keeps what it wrote, as any
    write does whose membership follows the list, also when it raises
    another error after that.

    A `__hash__` or `__eq__` method of an item that
    changes the list while one of them writes it, or that answers
    otherwise during the write than it did before it, is not supported.
    The list and its membership can then disagree, and the list does not
    detect it.

    An item or slice assignment of a value that equals the item it
    replaces, but is another object, makes the new object the member. The
    old item can change once it has left the list, and the stored object
    is still found.

    An error message writes the refused value without calling a method of
    it. A `str` or a number reads as in 4.2.2, cut after 180 characters,
    and a set of duplicates shows its first 8 items. Other builtin
    scalars, `Decimal`, `Fraction`, the `datetime` classes and classes
    read as their `repr`, containers item by item in at most 200
    characters, and any other value by its type, as `<Spam object>`. A
    `Decimal` subclass is written by its type as well where the `decimal`
    module is written in Python, as on PyPy, and so is a `Decimal` of that
    module with a stored field of a subclass of `int` or `str`, or with an
    exponent of more than six digits.

    >>> l = UniqueList(1, 2, 3)
    >>> l.append(4)
    >>> l.append(4)
    >>> l.insert(0, 4)
    >>> l.insert(0, 5)
    >>> l[1] = 10
    >>> l
    [5, 10, 2, 3, 4]

    Assigning an item to itself keeps it, including a NaN that does not
    compare equal to itself:

    >>> missing = float('nan')
    >>> samples = UniqueList(missing, on_duplicate='raise')
    >>> samples[0] = missing
    >>> len(samples)
    1

    A value that was removed or replaced can be added again:

    >>> l = UniqueList(1, 2, 3)
    >>> l[0] = 4
    >>> l.pop()
    3
    >>> l.extend([1, 2, 3])
    >>> l
    [4, 2, 1, 3]

    >>> l = UniqueList(1, 2, 3, on_duplicate='raise')
    >>> l.append(4)
    >>> l.append(4)
    Traceback (most recent call last):
    ...
    ValueError: Duplicate value: 4
    >>> l.insert(0, 4)
    Traceback (most recent call last):
    ...
    ValueError: Duplicate value: 4
    >>> 4 in l
    True
    >>> l[0]
    1
    >>> l[1] = 4
    Traceback (most recent call last):
    ...
    ValueError: Duplicate value: 4
    """

    _set: set[HT]
    #: The default lives on the class, so that a subclass can set its own
    #: and a list that `pickle` created without `__init__` has one.
    on_duplicate: OnDuplicate = 'ignore'
    #: The writes that a list base after this class takes over, see
    #: `__init_subclass__`. `UniqueList` itself has no such base.
    _cooperative: typing.ClassVar[frozenset[str]] = frozenset()
    #: The class itself when its `append` is the one of `UniqueList` and no
    #: list base after it appends, so that `__init__` and `extend` can run
    #: the steps of `append` without calling it, see `_append_each`. Set by
    #: `__init_subclass__`, once per class.
    _plain_append_class: typing.ClassVar[type | None] = None

    def __new__(
        cls, *args: typing.Any, **kwargs: typing.Any
    ) -> 'typing_extensions.Self':
        """
        Creates the list with its membership set.

        `pickle` and `copy` create the list through `__new__` and refill it
        through `extend` or `append` without calling `__init__`, so the
        membership set has to exist before `__init__` runs. The `__new__`
        of a list base after this class can store items already, and they
        are the members then. Items that cannot all be members raise the
        error of `_strict_members`.

        Args:
            *args (typing.Any): Ignored, handled by `__init__`.
            **kwargs (typing.Any): Ignored, handled by `__init__`.

        Returns:
            typing_extensions.Self: The new list, empty unless a base
                stored items.
        """
        instance: typing_extensions.Self = super().__new__(cls)
        # `list.__new__` itself stores nothing.
        if cls is not UniqueList and _LIST_LEN(instance):
            instance._set = _strict_members(_LIST_COPY(instance))
        else:
            instance._set = set()

        return instance

    def __init__(
        self,
        *args: HT,
        on_duplicate: OnDuplicate = 'ignore',
    ):
        """
        Initializes the UniqueList with optional duplicate handling behavior.

        Args:
            *args (HT): Initial values for the list.
            on_duplicate (OnDuplicate, optional): Behavior on duplicates.
                Defaults to 'ignore'.

        Raises:
            ValueError: If `on_duplicate` is neither 'ignore' nor 'raise'.
        """
        # The literals themselves, which need no check.
        if on_duplicate is _IGNORE or on_duplicate is _RAISE:
            self.on_duplicate = on_duplicate
        else:
            self.on_duplicate = _checked_on_duplicate(on_duplicate)

        kind: type[UniqueList[typing.Any]] = type(self)
        current: object = kind.append
        if kind is not UniqueList and (
            '__init__' in kind._cooperative or 'append' in kind._cooperative
        ):
            # Kept apart, so that the plain path creates no closure.
            self._as_one_write(self._init_through_base, args)
            return

        _LIST_INIT(self)
        self._set = set()
        if not args:
            return

        # The steps of `append` run inline only while the class and the
        # instance still find the `append` of this class, so that one
        # patched or assigned later is called, see `_UNIQUE_LIST_APPEND`.
        # A list of this class itself only has an `append` of its own
        # before `__init__` when `__init__` runs again, so only a subclass
        # reads the instance namespace here.
        if kind is UniqueList:
            plain: bool = current is _UNIQUE_LIST_APPEND
        else:
            plain = (
                kind._plain_append_class is kind
                and current is _UNIQUE_LIST_APPEND
                and 'append' not in self.__dict__
            )
        if plain:
            self._append_each(kind, args)
        else:
            for arg in args:
                self.append(arg)

    def _init_through_base(self, args: collections.abc.Sequence[HT]) -> None:
        """
        Fills the list when a list base after this class writes it.

        The `__init__` of a base can store items of its own, and the
        membership follows it as for any write, see `_through_base`.
        Without such an `__init__` the list is emptied as by `list`.

        Args:
            args (Sequence[HT]): The values to append.
        """
        if self._base_defines('__init__'):
            # Written out, so that the call of the base is plain to see.
            before: list[HT] = _LIST_COPY(self)
            members: set[HT] = self._set
            saved: set[HT] = members.copy()
            # The base can empty the list with `list.__init__` and add
            # items after that, which this class does not see happen. The
            # writes of the base ask a membership of the items the list
            # stores at that moment, see `_StoredMembers`.
            self._set = _StoredMembers(self)
            try:
                super().__init__()
            except BaseException as error:
                self._settle_base(before, members, saved, False, error)
                raise

            self._settle_base(before, members, saved, False, None)
        else:
            _LIST_INIT(self)
            self._set = set()

        for arg in args:
            self.append(arg)

    def _as_one_write(
        self,
        write: collections.abc.Callable[[collections.abc.Sequence[HT]], None],
        values: collections.abc.Sequence[HT],
    ) -> None:
        """
        Runs a write of several steps as one, for a list base that writes.

        Each step is reconciled on its own, see `_through_base`. When the
        membership cannot follow one of them, that step is put back, and
        so is everything the steps before it did: the list of before the
        first step, by position with the methods of `list`, and the
        membership set of before. The error is raised. An error of a step
        that the membership did follow is raised with the list as that
        step left it, as for a single write. Used by `extend`, `+=` and
        `__init__` when a list base after this class writes the list.

        Args:
            write (Callable[[Sequence[HT]], None]): The steps of the write.
            values (Sequence[HT]): The values that `write` writes.
        """
        before: list[HT] = _LIST_COPY(self)
        members: set[HT] = self._set
        saved: set[HT] = members.copy()
        undone: dict[int, list[BaseException]] = {}
        token: contextvars.Token[dict[int, list[BaseException]] | None] = (
            _UNDONE.set(undone)
        )
        try:
            write(values)
        except BaseException as error:
            _UNDONE.reset(token)
            if _was_undone(undone, self, error):
                self._put_back(before, members, saved, error)

            raise
        finally:
            # A traceback that a program keeps holds this frame, so the
            # errors of the writes that were put back are let go here
            # (CONT-R22-ROLLBACK-RETENTION).
            undone.clear()

        _UNDONE.reset(token)

    def _put_back(
        self,
        before: list[HT],
        members: set[HT],
        saved: set[HT],
        error: BaseException,
    ) -> None:
        """
        Puts the list and the membership of before a write back.

        The list is written by position with the methods of `list`, and
        the membership set of before is reinstated, see `_reinstate`. A
        write around this one, a write of several steps or a write of a
        list base that ran this one from inside it, is told, so that it
        puts its own write back as well, see `_as_one_write` and
        `_through_base`.

        Args:
            before (list[HT]): The stored items before the write.
            members (set[HT]): The membership set before the write.
            saved (set[HT]): A copy of its members before the write.
            error (BaseException): The error that the write raises. The
                write around it is put back only when this error, or one
                of an earlier write that was put back, reaches it, not for
                another one after the base caught them.
        """
        _LIST_SETITEM(self, slice(None), before)
        self._reinstate(members, saved)
        undone: dict[int, list[BaseException]] | None = _UNDONE.get()
        if undone is not None:
            undone.setdefault(id(self), []).append(error)

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """
        Describes the list for `pickle` and `copy` with its items in order.

        By default the items are restored through `append` into the list
        that `__new__` allocates. The `__new__` of a subclass or of a list
        base after this class can store items in it first, so the copy
        would start with those, and the items of the original would follow
        them or be refused as duplicates. For a class whose `__new__` is
        not the one of `UniqueList` with `list` after it, the items travel
        inside the state, and `__setstate__` replaces what the allocation
        stored with them.

        The default description is returned unchanged everywhere else, so
        `UniqueList` and its ordinary subclasses pickle as in 4.2.2. That
        includes a class that replaces `__reduce__`, `__reduce_ex__` or
        `__setstate__`, or has a list base after this class with a
        `__setstate__`, which expects that description: its copy starts
        with what its `__new__` stores and the items of the original follow
        it, in the order of 4.2.2. A list base after this class with a
        `__reduce__` or `__reduce_ex__` of its own describes the list, and
        its description is returned as it is.

        Args:
            protocol (typing.SupportsIndex): The pickle protocol.

        Returns:
            typing.Any: The default description, with the items moved into
                the state for a class that can store items when it is
                allocated, for protocol 2 and up.
        """
        reduced: typing.Any = super().__reduce_ex__(protocol)
        kind: type[UniqueList[HT]] = type(self)
        if kind is not UniqueList and (
            '__reduce_ex__' in kind._cooperative
            or '__reduce__' in kind._cooperative
        ):
            # A reducer of a list base after this class describes the list
            # as it did in 4.2.2.
            return reduced

        klass: typing.Any = kind
        if (
            operator.index(protocol) < 2
            or (
                _defining_class(klass, '__new__') is UniqueList
                and not self._base_defines('__new__')
            )
            or klass.__reduce__ is not object.__reduce__
            or klass.__reduce_ex__ is not _LIST_REDUCE_EX
            or klass.__setstate__ is not _LIST_SETSTATE
            or _provided_after(klass, '__setstate__', UniqueList)
        ):
            # Protocol 0 and 1 allocate through `list.__new__`, which stores
            # nothing. A subclass with its own `__reduce__` describes itself.
            # One with its own `__reduce_ex__` or `__setstate__` expects the
            # default state and items, and so does a list base after this
            # class with a `__setstate__`, which `pickle` calls after the
            # items and which can write the list.
            return reduced

        state: tuple[str, typing.Any, list[HT]] = (
            _UNIQUE_LIST_STATE,
            reduced[2],
            _LIST_COPY(self),
        )
        return reduced[0], reduced[1], state, None, None

    def __setstate__(self, state: typing.Any) -> None:
        """
        Restores the attributes and rebuilds the membership from the items.

        `copy` restores the attributes before the items and `pickle` restores
        them after the items. A stored membership set is only right in the
        second case, so the set is always derived from the items that are in
        the list at this point. They are read through the `__iter__` of
        `list` itself, so an `__iter__` of a subclass or of a list base after
        this class does not change them. The set is built when the restore
        raises as well, and items that cannot be members put the list and
        the membership of before back, see `_restored`.

        The state of `__reduce_ex__` for a class that can store items when
        it is allocated carries the items, which replace what the list
        stores after the attributes are restored.

        Args:
            state (typing.Any): The instance attributes, with the slot values
                when a subclass has slots, or the state of `__reduce_ex__`.
        """
        attributes: typing.Any = state
        items: list[HT] | None = None
        parts: tuple[typing.Any, ...] = ()
        received: object = state
        kind: type = type(received)
        if kind is tuple:
            parts = state

        if (
            len(parts) == 3
            and type(parts[0]) is str
            and parts[0] == _UNIQUE_LIST_STATE
            and type(parts[2]) is list
        ):
            attributes = parts[1]
            items = typing.cast('list[HT]', parts[2])

        before: list[HT] = _LIST_COPY(self)
        # A pickle of protocol 0 or 1 creates the list without `__new__`.
        members: set[HT] | None = getattr(self, '_set', None)
        if members is None:
            members = set()

        saved: set[HT] = members.copy()
        # A write of this list that a `__setstate__` of a list base runs,
        # and that is put back, puts the whole restore back when its error
        # reaches this one, as for `_as_one_write`.
        undone: dict[int, list[BaseException]] = {}
        token: contextvars.Token[dict[int, list[BaseException]] | None] = (
            _UNDONE.set(undone)
        )
        try:
            # A mixin after this class can have a `__setstate__` of its own,
            # and looking it up runs its code, as calling it does.
            inherited: typing.Any = getattr(super(), '__setstate__', None)
            _restore_attributes(self, attributes, inherited)
            if items is not None:
                _LIST_SETITEM(self, slice(None), items)
        except BaseException as error:
            _UNDONE.reset(token)
            if _was_undone(undone, self, error):
                self._put_back(before, members, saved, error)
                raise

            self._restored(before, members, saved, error)
            raise
        finally:
            # A traceback that a program keeps holds this frame, so the
            # errors of the writes that were put back are let go here
            # (CONT-R22-ROLLBACK-RETENTION).
            undone.clear()

        _UNDONE.reset(token)
        self._restored(before, members, saved, None)

    def _restored(
        self,
        before: list[HT],
        members: set[HT],
        saved: set[HT],
        error: BaseException | None,
    ) -> None:
        """
        Builds the membership from the items after the state is restored.

        This runs whether the restore returned or raised, because a
        `__setstate__` of a list base can store items and then raise. When
        the items cannot all be hashed or hold a duplicate, the items and
        the membership of before the restore are put back, and the error
        of the restore is raised with the failure as its context, or the
        failure itself without one, as for a write, see `_settle_base`.

        Args:
            before (list[HT]): The stored items before the restore.
            members (set[HT]): The membership set before the restore.
            saved (set[HT]): A copy of its members before the restore.
            error (BaseException | None): The error of the restore, if any.
        """
        try:
            self._set = _strict_members(_LIST_COPY(self))
        except BaseException as failure:
            self._put_back(
                before, members, saved, failure if error is None else error
            )
            if error is None:
                raise

            _chain(error, failure)

    def _duplicate_policy(self) -> OnDuplicate:
        """
        Returns the duplicate policy of this list after checking it.

        A subclass can set `on_duplicate` on the class and skip `__init__`,
        so the policy is checked every time it is read.

        Returns:
            OnDuplicate: The policy, `'ignore'` or `'raise'`.

        Raises:
            ValueError: If `on_duplicate` is neither 'ignore' nor 'raise'.
        """
        policy: object = self.on_duplicate
        # The literals themselves, which `__init__` stores, need no check.
        if policy is _RAISE or policy is _IGNORE:
            return policy

        return _checked_on_duplicate(policy)

    def _released(self, removed: list[HT]) -> None:
        """
        Takes the items that a removal took out of the list out of the set.

        This runs after the list is written, and a removal succeeds whatever
        happens here, as in 4.2.2. The items leave the set in one
        `difference_update`, each by the hash it has now, as 4.2.2 did, so
        a removal hashes each item once and takes time in the number of
        items it removes, not in the length of the list. When that raises,
        or leaves more items than the removal took out because the hash of
        an item changed after it was added, the membership is settled by
        `_release_failed`.

        Args:
            removed (list[HT]): The items the list no longer stores.
        """
        members: set[HT] = self._set
        remaining: int = len(members) - len(removed)
        try:
            members.difference_update(removed)
        except BaseException as error:
            self._release_failed(error, removed)
            return

        if len(members) != remaining:
            self._release_failed(None, removed)

    def _release_failed(
        self,
        error: BaseException | None,
        removed: collections.abc.Collection[HT],
    ) -> None:
        """
        Settles the membership after a release that raised or missed.

        The membership is built again from the items the list stores. When
        that fails, because an item cannot be hashed or compared, the items
        that the removal took out are put back, so that the set of before
        stays whole, as in 4.2.2: leaving out an item that cannot be hashed
        now would make a lookup of it answer False once its hash works
        again, while the list still holds it. An item whose hash changed
        goes back by the hash it has now. When putting them back raises as
        well, the set keeps what it holds by then, the accepted limit of a
        removal.
        No `Exception` of this reaches the caller, see `_survivor_members`.

        Args:
            error (BaseException | None): The error of the release, if any.
            removed (Collection[HT]): The items the list no longer stores.

        Raises:
            BaseException: An interruption that is not an `Exception`, of the
                release or of the build, once the membership is settled.
        """
        members: set[HT] | None
        interrupt: BaseException | None
        members, interrupt = _survivor_members(_LIST_COPY(self))
        if members is not None:
            self._set = members
        elif removed:
            with contextlib.suppress(Exception):
                self._set.update(removed)

        if interrupt is not None:
            raise interrupt

        if error is not None and not _is_subclass(type(error), Exception):
            raise error

    def __init_subclass__(cls, **kwargs: typing.Any) -> None:
        """
        Records which writes a list base after this class takes over.

        A list base between `UniqueList` and `list` with a write of its own
        gets that write through `super()`, see `_base_defines`. Which bases
        do is decided here, once per class, so that the writes of a class
        without such a base take the path of `UniqueList` itself without
        looking at the method resolution order. A method that a base gets
        after the class was created is not seen, and neither is a class
        created below a base whose `__init_subclass__` does not call that
        of the next class: it keeps the record of its parent.

        Args:
            **kwargs (typing.Any): Passed on to the next class.
        """
        super().__init_subclass__(**kwargs)
        cls._cooperative = _base_methods(cls, UniqueList, _COOPERATIVE_WRITES)
        # The class itself, so that a class below a base whose
        # `__init_subclass__` does not get here does not take the record of
        # its parent.
        cls._plain_append_class = (
            cls
            if 'append' not in cls._cooperative
            and _defining_class(cls, 'append') is UniqueList
            else None
        )

    def _base_defines(self, name: str) -> bool:
        """
        Tells whether a list base after this class defines a method.

        Such a base, a mixin between this class and `list`, gets the write
        through `super()`, as in 4.2.2, and can do anything with it. The
        write is then reconciled with the membership, see `_through_base`.
        Without one, the write goes to `list` itself, whose effect on the
        storage is known. The answer was recorded when the class was
        created, see `__init_subclass__`.

        Args:
            name (str): The name of the method, one of
                `_COOPERATIVE_WRITES`.

        Returns:
            bool: True when a class other than `list` provides the method
                that `super()` reaches from this class.
        """
        return name in type(self)._cooperative

    def _base_call(
        self,
        name: str,
        *args: typing.Any,
        removal: bool = False,
        **kwargs: typing.Any,
    ) -> typing.Any:
        """
        Calls a write of the list base after this class, see `_through_base`.

        Kept apart from the writes themselves, so that they create no
        closure when there is no such base. The method is looked up inside
        the call that `_through_base` reconciles, because the lookup runs
        code of the base as well, a descriptor that writes the list.

        Args:
            name (str): The name of the method.
            *args (typing.Any): The arguments of the write.
            removal (bool, optional): True for a removal. Defaults to False.
            **kwargs (typing.Any): The keyword arguments of the write.

        Returns:
            typing.Any: What the method of the base returns.
        """
        parent: typing.Any = super()
        return self._through_base(
            lambda: getattr(parent, name)(*args, **kwargs), removal
        )

    def _through_base(
        self,
        call: collections.abc.Callable[[], _T1],
        removal: bool = False,
    ) -> _T1:
        """
        Runs a write of a list base and makes the membership follow it.

        The base can write other items or positions than it was asked to,
        or write and then raise. After the call, on the normal and on the
        exceptional exit, the membership is derived from what really left
        and entered the storage, compared by identity, see
        `_settle_base`. The error of the call, if any, is the one raised.

        Args:
            call (Callable[[], _T1]): The write through `super()`.
            removal (bool, optional): True for `pop`, `remove`, `del` and
                `clear`, which keep what they removed whatever the
                membership does. Defaults to False.

        Returns:
            _T1: What the call returned.
        """
        before: list[HT] = _LIST_COPY(self)
        members: set[HT] = self._set
        saved: set[HT] = members.copy()
        undone: dict[int, list[BaseException]] = {}
        token: contextvars.Token[dict[int, list[BaseException]] | None] = (
            _UNDONE.set(undone)
        )
        try:
            result: _T1 = call()
        except BaseException as error:
            _UNDONE.reset(token)
            if not removal and _was_undone(undone, self, error):
                # A write of this list that the base ran from inside this
                # one was put back for this error, so this one is put back
                # whole as well.
                self._put_back(before, members, saved, error)
                raise

            self._settle_base(before, members, saved, removal, error)
            raise
        finally:
            # A traceback that a program keeps holds this frame, so the
            # errors of the writes that were put back are let go here
            # (CONT-R22-ROLLBACK-RETENTION).
            undone.clear()

        _UNDONE.reset(token)
        self._settle_base(before, members, saved, removal, None)
        return result

    def _settle_base(
        self,
        before: list[HT],
        members: set[HT],
        saved: set[HT],
        removal: bool,
        error: BaseException | None,
    ) -> None:
        """
        Reconciles the membership with the storage after a write of a base.

        When the storage holds the same objects as before, the membership
        set of before is put back, the same object with the same members,
        and nothing is hashed. Otherwise the objects that left are taken
        out of a copy of that set and the objects that entered are added
        to it, see `_reconciled`.

        When that fails, because an object cannot be hashed or the storage
        holds a duplicate, the storage of before is put back by position
        with the methods of `list`, and so is the membership set of before.
        The error of the write is then raised with the failure as its
        context, see `_chain`, or the failure itself without one. A removal
        is not put back: when the items it keeps cannot be members, it
        keeps the membership set of before and raises nothing for it, as
        in 4.2.2.

        Args:
            before (list[HT]): The stored items before the write.
            members (set[HT]): The membership set before the write.
            saved (set[HT]): A copy of its members before the write.
            removal (bool): True for a removal, see `_through_base`.
            error (BaseException | None): The error of the write, if any.
        """
        after: list[HT] = _LIST_COPY(self)
        left: list[HT]
        entered: list[HT]
        left, entered = _identity_delta(before, after)
        if not left and not entered:
            self._reinstate(members, saved)
            return

        reconciled: set[HT] | None
        interrupt: BaseException | None
        try:
            reconciled, interrupt = _reconciled(
                saved, left, entered, after, removal
            )
        except BaseException as failure:
            # The rest of a write around this one is taken back as well,
            # see `_put_back`.
            self._put_back(
                before, members, saved, failure if error is None else error
            )
            if error is None:
                raise

            _chain(error, failure)
            return

        if reconciled is None:
            # A removal whose survivors cannot be members keeps its result
            # and the membership of before, see `_survivor_members`.
            self._reinstate(members, saved)
        else:
            self._set = reconciled

        if interrupt is not None:
            if error is None:
                raise interrupt

            _chain(error, interrupt)

    def _reinstate(self, members: set[HT], saved: set[HT]) -> None:
        """
        Puts the membership set of before a write back, with its members.

        A write can change the set while it runs, through a method of this
        class that a list base calls. The members are copied back from
        `saved` then, which reuses the hashes that set stores. The sets are
        compared by the identities of their members, so an equal object of
        its own that took the place of a member is replaced as well, and
        no `__eq__` of an item is called.

        Args:
            members (set[HT]): The membership set before the write.
            saved (set[HT]): A copy of its members before the write.
        """
        self._set = members
        if len(members) != len(saved) or set(map(id, members)) != set(
            map(id, saved)
        ):
            members.clear()
            members.update(saved)

    def insert(self, index: typing.SupportsIndex, value: HT) -> None:
        """
        Inserts a value at the specified index, ensuring uniqueness.

        Args:
            index (typing.SupportsIndex): The index to insert the value at.
            value (HT): The value to insert.

        Raises:
            ValueError: If the value is a duplicate and `on_duplicate` is set
                to 'raise'.
        """
        # A list base after this class gets the index as it was given, as
        # in 4.2.2, and reads it itself. Otherwise the index first, as a
        # list reads it. Its `__index__` method can change the list, and
        # the check below has to see the result. An int is its own index,
        # so whether such a base exists is only asked for another index
        # and for a value that is no member.
        kind: type[UniqueList[HT]] = type(self)
        if type(index) is not int and (
            kind is UniqueList or 'insert' not in kind._cooperative
        ):
            index = _resolved_index(index)

        members: set[HT] = self._set
        if value in members:
            policy: object = self.on_duplicate
            if policy is not _IGNORE:
                _refuse(value, policy)
            return

        if kind is not UniqueList and 'insert' in kind._cooperative:
            self._base_call('insert', index, value)
            return

        # The list first, the membership after it, and the item goes again
        # when the value cannot enter the membership, as in `append`.
        _LIST_INSERT(self, index, value)
        try:
            members.add(value)
        except BaseException:
            # Where `list.insert` put it, within the bounds of the list as
            # it was before.
            _LIST_DELITEM(self, len(range(_LIST_LEN(self) - 1)[:index]))
            raise

    def append(self, value: HT) -> None:
        """
        Appends a value to the list, ensuring uniqueness.

        Args:
            value (HT): The value to append.

        Raises:
            ValueError: If the value is a duplicate and `on_duplicate` is set
                to 'raise'.
        """
        members: set[HT] = self._set
        if value in members:
            policy: object = self.on_duplicate
            if policy is not _IGNORE:
                _refuse(value, policy)
            return

        kind: type[UniqueList[HT]] = type(self)
        if kind is not UniqueList and 'append' in kind._cooperative:
            self._base_call('append', value)
            return

        # As in `insert`, written out because `append` is the most frequent
        # write: the list first, the membership after it, and the last
        # item goes again when the value cannot enter the membership.
        _LIST_APPEND(self, value)
        try:
            members.add(value)
        except BaseException:
            _LIST_DELITEM(self, -1)
            raise

    def extend(self, values: collections.abc.Iterable[HT]) -> None:
        """
        Extends the list with the values that are not in it yet.

        Args:
            values (Iterable[HT]): The values to append.

        When a list base after this class writes the list and the
        membership cannot follow it for one of the values, the list and
        the membership of before the first value are put back, see
        `_as_one_write`. Otherwise the values before one that failed stay,
        as for a `list`.

        Raises:
            ValueError: If `on_duplicate` is set to 'raise' and a value is
                already in the list or occurs more than once in `values`.
                The list is left unchanged in that case.
        """
        new_values: list[HT] = list(values)
        # As `_duplicate_policy`, without the call.
        policy: object = self.on_duplicate
        if policy is not _IGNORE and (
            policy is _RAISE or _checked_on_duplicate(policy) == _RAISE
        ):
            duplicates: set[HT] = self._find_duplicates(new_values)
            if duplicates:
                raise ValueError(f'Duplicate values: {_label(duplicates)}')

        kind: type[UniqueList[typing.Any]] = type(self)
        current: object = kind.append
        if kind is not UniqueList and 'append' in kind._cooperative:
            self._as_one_write(self._append_all, new_values)
            return

        if (
            (kind is UniqueList or kind._plain_append_class is kind)
            and current is _UNIQUE_LIST_APPEND
            and 'append' not in self.__dict__
        ):
            self._append_each(kind, new_values)
            return

        value: HT
        for value in new_values:
            self.append(value)

    def _append_each(
        self, kind: type, values: collections.abc.Sequence[HT]
    ) -> None:
        """
        Appends the values one by one, as `append` does for each.

        For a list of a class whose `append` is the one of `UniqueList`,
        without a list base after it that appends, see
        `_plain_append_class`, the steps of `append` run here for each
        value without a method call. The membership set and the policy are
        read for every value, as `append` reads them, and a value whose
        methods change the class of the list sends the values after it
        through `append`.

        Args:
            kind (type): The class of the list, checked for every value.
            values (Sequence[HT]): The values to append.
        """
        value: HT
        for value in values:
            if type(self) is not kind:
                self.append(value)
                continue

            members: set[HT] = self._set
            if value in members:
                policy: object = self.on_duplicate
                if policy is not _IGNORE:
                    _refuse(value, policy)
                continue

            _LIST_APPEND(self, value)
            try:
                members.add(value)
            except BaseException:
                _LIST_DELITEM(self, -1)
                raise

    def _append_all(self, values: collections.abc.Sequence[HT]) -> None:
        """
        Appends the values one by one, see `extend`.

        Args:
            values (Sequence[HT]): The values to append.
        """
        value: HT
        for value in values:
            self.append(value)

    # `list.__iadd__` accepts any iterable while `list.__add__` only accepts
    # a list. Typeshed ignores the same mismatch.
    def __iadd__(  # type: ignore[misc, override]
        self, values: collections.abc.Iterable[HT]
    ) -> 'typing_extensions.Self':
        """
        Extends the list in place, see `extend`.

        Args:
            values (Iterable[HT]): The values to append.

        Returns:
            typing_extensions.Self: The list itself.
        """
        self.extend(values)
        return self

    def __imul__(
        self, value: typing.SupportsIndex
    ) -> 'typing_extensions.Self':
        """
        Multiplies the list in place without ever repeating an item.

        A count below 1 empties the list, as it does for a regular list. A
        count above 1 would repeat every item, so the repeat goes through
        `extend` and follows `on_duplicate`.

        Args:
            value (typing.SupportsIndex): The number of times to repeat.

        Returns:
            typing_extensions.Self: The list itself.

        Raises:
            ValueError: If `on_duplicate` is set to 'raise' and a non-empty
                list is multiplied by more than 1.
        """
        count: int = operator.index(value)
        if count < 1:
            self.clear()
        elif count > 1:
            self.extend(self)

        return self

    def pop(self, index: typing.SupportsIndex = -1) -> HT:
        """
        Removes and returns the item at the given index.

        The item leaves the list first and the membership after that, see
        `_released`. An index that the list refuses is passed on to the
        list, which raises its own error. A base between this class and
        `list` with a `pop` of its own gets the index as it was given, as
        in 4.2.2, and decides which item leaves and what is returned, see
        `_through_base`.

        A removal that the list made is kept and its result returned: no
        `Exception` while the membership follows it reaches the caller,
        and an interruption that is not an `Exception`, such as
        `KeyboardInterrupt`, is raised once the membership is settled.

        Args:
            index (typing.SupportsIndex, optional): The index to pop.
                Defaults to the last item.

        Returns:
            HT: The removed item.
        """
        kind: type[UniqueList[HT]] = type(self)
        if kind is not UniqueList and 'pop' in kind._cooperative:
            # The base reads the index and decides which item leaves and
            # what is returned.
            popped: HT = self._base_call('pop', index, removal=True)
            return popped

        if type(index) is not int:
            index = _resolved_index(index)

        # As `_released` for one item, written out because `pop` is a
        # frequent write: one write of the list, which raises its own error
        # for an index it refuses, and one `set.remove`. Its `KeyError` for
        # an item it does not find settles the membership as a miss of
        # `discard` does, and so does a `KeyError` of a method of the item,
        # which `_release_failed` does not raise either.
        value: HT = _LIST_POP(self, index)
        try:
            self._set.remove(value)
        except KeyError:
            self._release_failed(None, ())
        except BaseException as error:
            self._release_failed(error, ())

        return value

    def remove(self, value: HT) -> None:
        """
        Removes a value from the list.

        The stored items are searched once, in order, as `list.remove`
        does, by `operator.indexOf` over the iterator of `list` itself: an
        item that is the value itself matches without a comparison, and
        otherwise `item == value` decides, with the item on the left. The
        membership is not asked, so every comparison runs once, in the
        order of 4.2.2, and the error of one is passed on as it is, with
        the list untouched, also a `ValueError` like the one of a miss: a
        miss is told by the iterator, which ran out of items, see
        `_searched_to_the_end`. The item that matches leaves the list first
        and the membership after that, see `_released`. A value that is
        not in the list raises the `ValueError` of `list.remove` of
        CPython, without another comparison and without its `__repr__`.

        A list base after this class with a `remove` of its own gets the
        value, as in 4.2.2, and searches for it and removes it itself, see
        `_through_base`. A `__delitem__` of such a base is not called, as
        in 4.2.2.

        A removal that the list made is kept and its result returned: no
        `Exception` while the membership follows it reaches the caller,
        and an interruption that is not an `Exception`, such as
        `KeyboardInterrupt`, is raised once the membership is settled.

        Args:
            value (HT): The value to remove.

        Raises:
            ValueError: If the value is not in the list.
        """
        kind: type[UniqueList[HT]] = type(self)
        if kind is not UniqueList and 'remove' in kind._cooperative:
            self._base_call('remove', value, removal=True)
            return

        if _REMOVES_LIKE_CPYTHON:
            # `list.remove` of CPython searches as described above: in
            # order, the item itself first, then `item == value`, and its
            # miss raises `_REMOVE_MISS` without a context. The value leaves
            # the membership by its own hash, as in 4.2.2.
            _LIST_REMOVE(self, value)
            try:
                self._set.remove(value)
            except KeyError:
                self._release_failed(None, ())
            except BaseException as error:
                self._release_failed(error, ())

            return

        position: int
        iterator: collections.abc.Iterator[HT] = _LIST_ITER(self)
        try:
            position = _INDEX_OF(iterator, value)
        except ValueError:
            if not _searched_to_the_end(iterator, self):
                raise

            position = -1

        if position < 0:
            # Outside the handler, so that the error has no context. The
            # message names no value, so no `__repr__` of it runs, also on
            # PyPy, whose `list.remove` writes the value.
            raise ValueError(_REMOVE_MISS)

        # As `pop`: one write of the list and one `discard`, see
        # `_released`. The item is still a member whenever that fails.
        item: HT = _LIST_GETITEM(self, position)
        _LIST_DELITEM(self, position)
        members: set[HT] = self._set
        remaining: int = len(members) - 1
        try:
            members.discard(item)
        except BaseException as error:
            self._release_failed(error, ())
            return

        if len(members) != remaining:
            self._release_failed(None, ())

    def clear(self) -> None:
        """
        Removes all items from the list.

        A list base after this class with a `clear` of its own decides
        what leaves, and the membership follows, see `_through_base`.

        A removal that the list made is kept and its result returned: no
        `Exception` while the membership follows it reaches the caller,
        and an interruption that is not an `Exception`, such as
        `KeyboardInterrupt`, is raised once the membership is settled.
        """
        if type(self) is not UniqueList and self._base_defines('clear'):
            self._base_call('clear', removal=True)
            return

        _LIST_CLEAR(self)
        self._set.clear()

    def reverse(self) -> None:
        """
        Reverses the list in place.

        A list base after this class with a `reverse` of its own can
        change the items as well, and the membership follows, see
        `_through_base`.
        """
        if type(self) is not UniqueList and self._base_defines('reverse'):
            self._base_call('reverse')
            return

        _LIST_REVERSE(self)

    @typing.overload
    def sort(self, *, key: None = None, reverse: bool = False) -> None:
        """Overload: sort by the items themselves, as `list.sort` does."""

    @typing.overload
    def sort(
        self,
        *,
        key: collections.abc.Callable[[HT], typing.Any],
        reverse: bool = False,
    ) -> None:
        """Overload: sort by what a key function returns for each item."""

    def sort(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        """
        Sorts the list in place and keeps the membership in sync.

        It takes what `list.sort` takes, `key` and `reverse`, and shows the
        signature of `list.sort` to `inspect.signature` and `help`.

        The list is empty while `list.sort` sorts it, on CPython and PyPy
        alike, and a sort ends with the items it started with: what a key
        function adds to the list or removes from it is discarded. An empty
        set stands in for the membership while the list is sorted, so a key
        function that asks `v in l` gets False, as the empty list shows,
        where 4.2.2 answered from the membership of before the sort. The
        membership set of the moment the sort started is put back when the
        sort ends, whether the sort succeeded or not, the same object with
        the same member objects, because nothing changed it. It is not
        built again from the items, which would hash them, and that can
        fail for an item that changed after it was added.

        A list base after this class with a `sort` of its own gets the
        positional and keyword arguments of the caller as they are, the
        keywords in their order, and no others, as in 4.2.2, where
        `UniqueList` had no `sort`, and reads them itself, so a base can
        take a positional argument or a keyword of its own. It can leave
        other objects in the list, so the membership follows what left and
        entered the list, compared by identity, as for every write of such
        a base, see `_through_base`. When that fails, the list and the
        membership of before the sort are put back and the error is raised.

        Without such a base, a positional argument or another keyword goes
        to `list.sort` as it is, which refuses it with its own `TypeError`
        on CPython and takes `key` and `reverse` by position on PyPy, where
        a `reverse` that the call names once is read first, see
        `_read_sort_reverse`. Otherwise `reverse` is read before the sort,
        because reading it can run code as well: the `__bool__` or
        `__index__` method of the object that was passed. What that method
        does to the list happens before the sort and stays. The interpreter
        reads it, on a list of two numbers, so it accepts and refuses the
        same objects as the `sort` of a list.

        Args:
            *args (typing.Any): Passed on as they are, see above.
            **kwargs (typing.Any): `key`, a function that returns the value
                to compare an item by, which defaults to the item itself,
                and `reverse`, which sorts in descending order and defaults
                to False. Other keywords are passed on, see above.
        """
        if type(self) is not UniqueList and self._base_defines('sort'):
            self._sort_through_base(args, kwargs)
            return

        members: set[HT]
        if not kwargs and not args:
            # The plain sort, as below without arguments to read.
            members = self._set
            self._set = set()
            try:
                _LIST_SORT(self)
            finally:
                self._set = members

            return

        if args or not _SORT_KEYWORDS.issuperset(kwargs):
            self._sort_as_a_list(args, kwargs)
            return

        reverse: object = kwargs.get('reverse', False)
        descending: bool
        if reverse is False:
            descending = False
        elif reverse is True:
            descending = True
        else:
            descending = _descending(reverse)

        key: collections.abc.Callable[[HT], typing.Any] | None = kwargs.get(
            'key'
        )
        members = self._set
        # What a key function writes goes to the stand-in and is discarded
        # with it, as `list.sort` discards what it writes to the list.
        self._set = set()
        try:
            _LIST_SORT(self, key=key, reverse=descending)
        finally:
            self._set = members

    # `inspect.signature` follows `__wrapped__`, so it shows the keywords
    # and defaults of `list.sort`, as it did in 4.2.2, where `UniqueList`
    # had no `sort`. They come from `_list_sort_signature`, written in
    # Python, and not from `list.sort` itself, whose signature PyPy 3.10
    # shows without defaults and which `doctest` of Python 3.11 cannot
    # unwrap to code. Nothing else is copied.
    functools.update_wrapper(
        sort, _list_sort_signature, assigned=(), updated=()
    )

    def _sort_through_base(
        self, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> None:
        """
        Sorts through a list base with the arguments the caller passed.

        The arguments are handed on as they are, the keywords in their
        order, a keyword that `_base_call` reads itself, such as `removal`,
        included.

        Args:
            args (tuple[typing.Any, ...]): The positional arguments.
            kwargs (dict[str, typing.Any]): The keyword arguments.
        """
        parent: typing.Any = super()
        self._through_base(lambda: parent.sort(*args, **kwargs))

    def _sort_as_a_list(
        self, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> None:
        """
        Sorts with `list.sort` and the arguments the caller passed.

        For a call with a positional argument or a keyword other than `key`
        and `reverse`, which `list.sort` refuses on CPython before it reads
        an argument, and takes by position on PyPy. The membership stands
        aside as for every sort, see `sort`.

        Args:
            args (tuple[typing.Any, ...]): The positional arguments.
            kwargs (dict[str, typing.Any]): The keyword arguments.
        """
        if _SORT_BY_POSITION:
            # As in `sort`, `reverse` is read before the membership stands
            # aside, so what reading it adds to the list stays a member.
            args, kwargs = _read_sort_reverse(args, kwargs)

        members: set[HT] = self._set
        self._set = set()
        try:
            _LIST_SORT(self, *args, **kwargs)
        finally:
            self._set = members

    def _find_duplicates(
        self,
        values: list[HT],
        replaced: collections.abc.Set[HT] = frozenset(),
    ) -> set[HT]:
        """
        Finds the values that would break uniqueness when added.

        Args:
            values (list[HT]): The values to add.
            replaced (Set[HT], optional): Items that leave the list in the
                same operation, so that adding them again is allowed.

        Returns:
            set[HT]: The values that occur more than once in `values` or
                that are already in the list and not in `replaced`.
        """
        seen: set[HT] = set()
        duplicates: set[HT] = set()
        for value in values:
            if value in seen or (value in self._set and value not in replaced):
                duplicates.add(value)
            seen.add(value)

        return duplicates

    def __contains__(self, item: HT) -> bool:  # type: ignore[override]
        """
        Checks if the list contains the specified item.

        Args:
            item (HT): The item to check for.

        Returns:
            bool: True if the item is in the list, False otherwise.
        """
        try:
            return item in self._set
        except TypeError:
            # An unhashable item cannot be in the set, but it can still be
            # equal to an item in the list.
            return super().__contains__(item)

    @typing.overload
    def __setitem__(self, indices: typing.SupportsIndex, values: HT) -> None:
        """Overload: assign a single value at an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[HT]
    ) -> None:
        """Overload: assign an iterable of values to a slice."""

    def __setitem__(
        self,
        indices: slice | typing.SupportsIndex,
        values: collections.abc.Iterable[HT] | HT,
    ) -> None:
        """
        Sets the item(s) at the specified index/indices, ensuring uniqueness.

        Args:
            indices (slice | typing.SupportsIndex): The index or
                slice to set the value(s) at.
            values (Iterable[HT] | HT): The value(s) to set.

        Raises:
            RuntimeError: If `on_duplicate` is 'ignore' and setting slices.
            ValueError: If the value(s) are duplicates and `on_duplicate` is
                set to 'raise'.
        """
        if type(indices) is slice:
            self._set_slice(
                indices, typing.cast(collections.abc.Iterable[HT], values)
            )
            return

        kind: type[UniqueList[HT]] = type(self)
        if kind is not UniqueList and '__setitem__' in kind._cooperative:
            self._set_index_through_base(indices, typing.cast(HT, values))
            return

        # A single item. A replacement is one write: when the membership
        # cannot follow it, the list and the membership of before stay and
        # the first error is raised. Every step is one operation on the
        # membership set, so it takes the same time on a list of any
        # length:
        #
        # 1. The new value enters the set. When that raises, nothing has
        #    changed.
        # 2. The old item leaves it, by the hash it got before anything was
        #    written. When that raises, the new value leaves the set again,
        #    see `_withdraw`.
        # 3. The list is written.
        #
        # Every comparison runs before the write, so none of them sees the
        # list with the new value in it. When the old item cannot be hashed
        # or is not found, because its hash changed, the list is written and
        # the membership is built from the stored items instead, see
        # `_replace_and_rebuild`.
        index: typing.Any = indices
        value: typing.Any = values
        # Read once, so that the lookup and the assignment below use the
        # same position. The item is read from the list itself, as in
        # `_set_slice`.
        if type(index) is not int:
            resolved: typing.Any = _resolved_index(index)
            index = resolved

        old_value: HT = _LIST_GETITEM(self, index)
        # The position of the old item, for taking the write back. It is
        # taken right after the lookup, before any method of an item runs.
        # The lookup accepted the index, so it is an int within the list.
        position: int = index if index >= 0 else index + _LIST_LEN(self)
        if value in self._set:
            self._set_member(index, old_value, value)
            return

        # The old item is hashed before anything is written, so that it
        # leaves the membership by the hash it had then.
        leaving: set[HT] | None
        try:
            leaving = {old_value}
        except Exception:
            leaving = None

        if leaving is None or value is old_value:
            self._replace_and_rebuild(index, position, old_value, value)
            return

        members: set[HT] = self._set
        members.add(value)
        remaining: int = len(members) - 1
        try:
            members.difference_update(leaving)
        except BaseException as error:
            self._withdraw(value, error)
            raise

        if len(members) != remaining:
            self._replace_and_rebuild(
                index, position, old_value, value, added=True
            )
            return

        try:
            _LIST_SETITEM(self, index, value)
        except BaseException as error:
            # Only when a method of an item that ran above shortened the
            # list. The list is as it was, so the membership follows it.
            self._follow_storage(error)
            raise

    def _set_slice(
        self, indices: slice, values: collections.abc.Iterable[HT]
    ) -> None:
        """
        Replaces a slice of the list and keeps the membership in sync.

        The new values can reuse the items they replace. They cannot repeat
        each other or an item that stays in the list.

        The membership after the assignment is built before the list is
        written. The replaced items leave it by their hash. When one of them
        is not found that way, because its hash changed after it was added,
        the membership is built from the items the list will store instead,
        and when that raises, as for a duplicate, nothing is written and the
        error is raised. A stored item whose hash changed is found by its
        old hash only, so one that stays in the list is not found by the
        check for duplicates, and assigning it to another position stores
        it twice, as in 4.2.2.

        Args:
            indices (slice): The slice to replace.
            values (Iterable[HT]): The values to store.

        Raises:
            RuntimeError: If `on_duplicate` is 'ignore'.
            ValueError: If storing the values would create a duplicate, or
                if the step of the slice is zero.
        """
        # As `_duplicate_policy`, without the call.
        policy: object = self.on_duplicate
        if policy is _IGNORE or (
            policy is not _RAISE and _checked_on_duplicate(policy) == _IGNORE
        ):
            raise RuntimeError(
                'ignore mode while setting slices introduces ambiguous '
                'behaviour and is therefore not supported'
            )

        # A list base after this class gets the slice as it was given, as
        # in 4.2.2, which read its parts for the lookup below as well.
        cooperative: bool = '__setitem__' in type(self)._cooperative
        # Otherwise the slice first. A list reports a slice it cannot use,
        # a zero step for example, before it looks at the values. Every
        # part of the slice is read once, so that the read and the write
        # below select the same positions.
        if not cooperative:
            indices = _resolved_slice(indices)

        # The values next, because producing them can change the list. The
        # items to replace are read after that, through the `__getitem__` of
        # `list` itself. A subclass, or a list base after this class, can
        # override it to show other items than the ones the assignment
        # replaces.
        new_values: list[HT] = list(values)
        old_values: list[HT] = _LIST_GETITEM(self, indices)
        replaced: set[HT] = set(old_values)
        duplicates: set[HT] = self._find_duplicates(
            new_values, replaced=replaced
        )
        if duplicates:
            raise ValueError(f'Duplicate values: {_label(duplicates)}')

        if cooperative:
            self._base_call('__setitem__', indices, new_values)
            return

        # Every value is hashed here, before the list changes, and the
        # membership after the assignment is built here as well. A
        # `__hash__` or `__eq__` can raise, and after the assignment that
        # would leave the items that were replaced behind as members.
        # The replaced items leave first, so that a new value equal to one
        # of them becomes the member that stands for it: the list stores
        # the new value, and the old one can change once it has left.
        live: set[HT] = self._set
        members: set[HT] = live.difference(replaced)
        if len(members) == len(live) - len(replaced):
            members.update(new_values)
        else:
            # A replaced item is not found by the hash it has now, because
            # its hash changed after it was added, and would stay a member.
            # The membership is built from the items the list will store
            # instead, which refuses what cannot be a member before the
            # list changes.
            stored: list[HT] = _LIST_COPY(self)
            _LIST_SETITEM(stored, indices, new_values)
            members = _strict_members(stored)

        # The new set is installed once the list holds the values, as for a
        # write of a single item.
        _LIST_SETITEM(self, indices, new_values)
        # Nothing is hashed or compared from here on.
        self._set = members

    def _set_index_through_base(
        self, index: typing.SupportsIndex, value: HT
    ) -> None:
        """
        Replaces a single item through the `__setitem__` of a list base.

        As in 4.2.2: the old item is looked up with the index as it was
        given, a duplicate is refused or ignored, and the base gets the
        index as it was given, so that it reads it itself. The membership
        follows what the base wrote, see `_through_base`.

        Args:
            index (typing.SupportsIndex): The index to replace.
            value (HT): The value to store.

        Raises:
            ValueError: If the value is a duplicate of another item and
                `on_duplicate` is set to 'raise'.
        """
        old_value: HT = _LIST_GETITEM(self, index)
        if value in self._set and self._duplicate_of_another(old_value, value):
            return

        self._base_call('__setitem__', index, value)

    def _duplicate_of_another(self, old_value: HT, value: HT) -> bool:
        """
        Applies the policy to a member that another item stands for.

        The value stands for the item it replaces when a set of that item
        holds it: the same object, or one of the same hash that the item
        compares equal to, with the item on the left, as the membership
        compares. `!=` and a reflected `==` are not asked, so they cannot
        let a value that another position stores replace the item. An item
        that cannot be hashed any more is compared with `==` alone.

        Args:
            old_value (HT): The item that the value would replace.
            value (HT): The value, which the membership holds.

        Returns:
            bool: True when the value does not stand for the item, so that
                it is a duplicate and ignored. One that is refused raises
                instead.
        """
        if value is old_value:
            return False

        same: bool
        try:
            same = value in {old_value}
        except Exception:
            same = bool(old_value == value)

        if not same:
            policy: object = self.on_duplicate
            if policy is not _IGNORE:
                _refuse(value, policy)
            return True

        return False

    def _set_member(
        self, index: typing.SupportsIndex, old_value: HT, value: HT
    ) -> None:
        """
        Stores a value that the membership holds, unless it is a duplicate.

        Args:
            index (typing.SupportsIndex): The index to replace.
            old_value (HT): The item at the index.
            value (HT): The value, which the membership holds.
        """
        if value is old_value:
            # The item replaces itself and stays a member the whole time.
            _LIST_SETITEM(self, index, value)
            return

        if self._duplicate_of_another(old_value, value):
            return

        self._assign_known(index, value)

    def _assign_known(self, index: typing.SupportsIndex, value: HT) -> None:
        """
        Stores a value that the membership holds over the item it equals.

        Args:
            index (typing.SupportsIndex): The index to replace.
            value (HT): The value to store, an object equal to the item.
        """
        # An equal object of its own becomes the member that stands for
        # the item, because the list stores it and the old item can change
        # once it has left. The new set is built before the write, as for
        # a slice.
        swapped: set[HT] = self._set.copy()
        swapped.discard(value)
        swapped.add(value)
        _LIST_SETITEM(self, index, value)
        self._set = swapped

    def _replace_and_rebuild(
        self,
        index: typing.SupportsIndex,
        position: int,
        old: HT,
        value: HT,
        *,
        added: bool = False,
    ) -> None:
        """
        Replaces an item whose membership entry cannot be found.

        The old item cannot be hashed, or its hash changed after it was
        added, or it is the value itself with a changed hash. The list is
        written and a new membership is built from the stored items. When
        that fails, the old item goes back to its position, the value
        leaves the membership when it entered it, and the error is raised.

        Args:
            index (typing.SupportsIndex): The index to replace.
            position (int): The same position, counted from the start.
            old (HT): The item that is replaced.
            value (HT): The value to store.
            added (bool, optional): Whether the value entered the
                membership already. Defaults to False.
        """
        _LIST_SETITEM(self, index, value)
        try:
            rebuilt: set[HT] = _strict_members(_LIST_COPY(self))
        except BaseException as error:
            _LIST_SETITEM(self, position, old)
            if added:
                self._withdraw(value, error)
            raise

        self._set = rebuilt

    def _withdraw(self, value: HT, error: BaseException) -> None:
        """
        Takes a value out of the membership again after a failed write.

        The list does not store the value, so the membership must not hold
        it. Taking it out is one `discard`, and when that raises, the
        membership is built from the stored items, see `_follow_storage`.
        When that raises as well, the value stays a member, which is the
        accepted limit of an item assignment. The caller raises `error`
        after this, and every later failure is attached to it as its
        context, see `_chain`.

        Args:
            value (HT): The value that entered the membership.
            error (BaseException): The error the caller raises.
        """
        try:
            self._set.discard(value)
        except BaseException as failure:
            _chain(error, failure)
            self._follow_storage(error)

    def _follow_storage(self, error: BaseException) -> None:
        """
        Builds the membership from the stored items after a failed write.

        When that raises, the membership stays as it is and the failure is
        attached to `error`, which the caller raises, see `_chain`.

        Args:
            error (BaseException): The error the caller raises.
        """
        try:
            self._set = _strict_members(_LIST_COPY(self))
        except BaseException as failure:
            _chain(error, failure)

    def __delitem__(self, index: typing.SupportsIndex | slice) -> None:
        """
        Deletes the item(s) at the specified index/indices.

        The items leave the list first and the membership after that, see
        `_released`.

        A removal that the list made is kept and its result returned: no
        `Exception` while the membership follows it reaches the caller,
        and an interruption that is not an `Exception`, such as
        `KeyboardInterrupt`, is raised once the membership is settled.

        Args:
            index (typing.SupportsIndex | slice): The index or slice
                to delete the item(s) at.
        """
        if type(self) is not UniqueList and self._base_defines('__delitem__'):
            # A list base after this class gets the index or the slice as
            # it was given, as in 4.2.2, which looked the items up with it
            # first, so that an index the list refuses raises before the
            # base is called.
            _LIST_GETITEM(self, index)
            self._base_call('__delitem__', index, removal=True)
            return

        # The index or the parts of the slice are read once, so that the
        # lookup and the deletion below select the same items. The items
        # are read from the list itself, as in `_set_slice`.
        removed: list[HT]
        if type(index) is slice:
            index = _resolved_slice(index)
            removed = _LIST_GETITEM(self, index)
        else:
            if type(index) is not int:
                index = _resolved_index(index)

            # One item leaves as in `pop`, without a list of it.
            item: HT = _LIST_GETITEM(self, index)
            _LIST_DELITEM(self, index)
            try:
                self._set.remove(item)
            except KeyError:
                self._release_failed(None, (item,))
            except BaseException as error:
                self._release_failed(error, (item,))

            return

        _LIST_DELITEM(self, index)
        self._released(removed)


#: The `__setstate__` that understands the state of `UniqueList.__reduce_ex__`.
#: A subclass that replaces it gets the default state.
_LIST_SETSTATE: collections.abc.Callable[..., None] = vars(UniqueList)[
    '__setstate__'
]
#: The `__reduce_ex__` that writes that state. A subclass that replaces it
#: gets the default description to build on.
_LIST_REDUCE_EX: collections.abc.Callable[..., typing.Any] = vars(UniqueList)[
    '__reduce_ex__'
]


# Type hinting `collections.deque` does not work consistently between Python
# runtime, mypy and pyright currently so we have to ignore the errors
#: The methods of a `SliceableDeque` that a deque base after it can take
#: over, see `SliceableDeque.__init_subclass__`.
_COOPERATIVE_DEQUE_METHODS: frozenset[str] = frozenset(('__getitem__',))

#: The `append` that `UniqueList` defines. `__init__` and `extend` run its
#: steps inline only while `type(self).append` is still this function and
#: the instance has no `append` of its own, so an `append` assigned to the
#: class or the instance later, `mock.patch.object` included, is called as
#: in 5.0.0.
_UNIQUE_LIST_APPEND: typing.Any = vars(UniqueList)['append']


class SliceableDeque(typing.Generic[T], collections.deque[T]):
    """
    A deque that supports slicing and enhanced equality checks.

    A slice is a new deque of the same class with the same `maxlen` and a
    shallow copy of the instance attributes. It is created without calling
    `__new__` or `__init__` of a subclass, so their signatures do not matter.

    Methods::

        __getitem__(index: typing.SupportsIndex | slice) ->
            T | 'SliceableDeque[T]':
            Returns the item or slice at the given index.
        __eq__(other: typing.Any) -> bool:
            Checks equality with another object, allowing for comparison with
             lists, tuples, sets and frozensets.
        pop(index: int = -1) -> T:
            Removes and returns the item at the given index. Only supports
            the first and the last item.

    Item assignment and deletion, `insert`, `remove` and `pop` write the
    storage with the methods of `collections.deque` itself, whatever a
    deque base after this class defines, and count positions in the items
    the deque stores, whatever a `__len__` of a subclass reports, see
    `__init_subclass__`. A deque base after this class with a
    `__getitem__` of its own gets an index other than a slice as the
    caller gave it.
    """

    #: The methods that a deque base after this class provides, see
    #: `__init_subclass__`.
    _cooperative: typing.ClassVar[frozenset[str]] = frozenset()

    @typing.overload
    def __getitem__(self, index: typing.SupportsIndex) -> T:
        """Overload: an integer index returns a single item."""

    @typing.overload
    def __getitem__(self, index: slice) -> 'SliceableDeque[T]':
        """Overload: a slice returns a new ``SliceableDeque``."""

    def __getitem__(
        self, index: typing.SupportsIndex | slice
    ) -> T | 'SliceableDeque[T]':
        """
        Return the item or slice at the given index.

        Args:
            index (typing.SupportsIndex | slice): The index or
             slice to retrieve.

        Returns:
            T | 'SliceableDeque[T]': The item or slice at the
            given index.

        Raises:
            IndexError: If the index is out of range, however large it is.
            TypeError: If the index is neither a slice nor an integer.

        Examples:
            >>> d = SliceableDeque[int]([1, 2, 3, 4, 5])
            >>> d[1:4]
            SliceableDeque([2, 3, 4])

            >>> d = SliceableDeque[str](['a', 'b', 'c'])
            >>> d[-2:]
            SliceableDeque(['b', 'c'])

            A slice of a bounded deque is bounded as well:

            >>> d = SliceableDeque(range(10), maxlen=5)
            >>> d[1:4]
            SliceableDeque([6, 7, 8], maxlen=5)
        """
        kind: type[SliceableDeque[T]] = type(self)
        if (
            kind is not SliceableDeque
            and type(index) is not slice
            and '__getitem__' in kind._cooperative
        ):
            # A deque base after this class looks the item up with the
            # index as the caller gave it, as in 4.2.2, and its errors are
            # its own, as they are for a slice.
            return super().__getitem__(index)

        position: int
        if type(index) is int:
            # Its own index, and reading it runs no code.
            position = index
        elif type(index) is slice:
            if kind is SliceableDeque:
                # `_slice_items` and `_from_items` for this class itself,
                # without the calls.
                return self._exact_slice(index)

            # Every part of the slice is read before the length. A part
            # with an `__index__` method can change the deque, and the
            # positions have to fit the deque as it is after that.
            index = _resolved_slice(index)
            start, stop, step = index.indices(len(self))
            return self._from_items(self._slice_items(start, stop, step))
        else:
            # Outside the handler below. An `OverflowError` that the
            # `__index__` of the index raises is not about the size of the
            # result and is passed on as it is.
            position = operator.index(index)

        try:
            found: T = _DEQUE_GETITEM(self, position)
        except OverflowError as error:
            # A plain deque reports an index that does not fit the index
            # size as out of range. The method call above does not.
            raise IndexError(str(error)) from error

        return found

    def _exact_slice(self, index: slice) -> 'SliceableDeque[T]':
        """
        Returns a slice of a deque of this class itself.

        The steps of `__getitem__`, `_slice_items` and `_from_items` for
        this class, which defines neither `__new__`, `__init__`, `maxlen`
        nor slots, and whose length is the number of items it stores.

        Args:
            index (slice): The slice as it was given.

        Returns:
            SliceableDeque[T]: The new deque.
        """
        # Every part of the slice is read before the length, see
        # `__getitem__`.
        index = _resolved_slice(index)
        start: int
        stop: int
        step: int
        start, stop, step = index.indices(len(self))
        positions: range = range(start, stop, step)
        items: collections.abc.Iterable[T]
        if len(positions) <= 1:
            # The lookup of an index, see `_slice_items`.
            items = [_DEQUE_GETITEM(self, position) for position in positions]
        elif step > 0:
            items = itertools.islice(_DEQUE_ITER(self), start, stop, step)
        else:
            last: int = _DEQUE_LEN(self) - 1
            items = itertools.islice(
                _DEQUE_REVERSED(self), last - start, last - stop, -step
            )

        result: SliceableDeque[T] = SliceableDeque(items, self.maxlen)
        attributes: dict[str, typing.Any] = _DEQUE_DICT.__get__(self)
        if attributes:
            _DEQUE_DICT.__get__(result).update(attributes)
        return result

    def _slice_items(
        self, start: int, stop: int, step: int
    ) -> collections.abc.Iterable[T]:
        """
        Selects the items of a slice in a single pass over the deque.

        Looking up an item by position walks the deque from one of its
        ends, so a lookup per item makes a slice quadratic. One pass over
        the deque, or over its reverse for a negative step, is linear.

        The pass reads the deque as `collections.deque` iterates it, so an
        `__iter__` or `__reversed__` of a subclass does not change what a
        slice holds. It selects the positions that the length from
        `__len__` gives, counted in the items the deque stores. When one of
        them is past those items the slice is read one lookup per item, as
        in 4.2.2, and on CPython that lookup raises `IndexError`. A
        subclass that overrides `__getitem__` decides what the item at a
        position is. Its slices are read through that method, one lookup
        per item, by subscription as an index is read, so a `__getitem__`
        stored on the instance changes a slice as little as an index. So
        does a base after this class with a `__getitem__` of its own, which
        an index reaches as well: its slices are read one lookup per item,
        as an index reads them.

        Args:
            start (int): The first position, as `slice.indices` returns it.
            stop (int): The position to stop before.
            step (int): The distance between two positions, never 0.

        Returns:
            Iterable[T]: The selected items in the order of the slice.
        """
        positions: range = range(start, stop, step)
        # Read from the namespaces on every call, so that neither a
        # metaclass nor a lookup assigned to the class later can hide it.
        # This class itself reads the items it stores.
        kind: type = type(self)
        plain: bool = kind is SliceableDeque
        if (
            not plain
            and _defining_class(kind, '__getitem__') is not SliceableDeque
        ):
            # Subscription, which finds `__getitem__` on the class as an
            # index does. A `__getitem__` stored on the instance does not
            # answer for an index, so it does not answer for a slice either.
            return map(operator.getitem, itertools.repeat(self), positions)

        base: type[collections.deque[T]] = collections.deque
        # The positions come from the length that `__len__` reports, the
        # pass reads the items the deque stores.
        stored: int = _DEQUE_LEN(self)
        if (
            len(positions) <= 1
            or (
                not plain
                and _defining_class(kind, '__getitem__', SliceableDeque)
                is not base
            )
            or max(positions[0], positions[-1]) >= stored
        ):
            # The lookup of an index. At most one lookup covers a step that
            # is too large for `itertools.islice`, which can never select a
            # second item. A position past the stored items raises the
            # error of that lookup, as it did in 4.2.2.
            lookup: collections.abc.Callable[[int], T] = super().__getitem__
            return [lookup(position) for position in positions]

        if step > 0:
            return itertools.islice(base.__iter__(self), start, stop, step)

        # The same positions counted from the right end of the storage.
        last: int = stored - 1
        return itertools.islice(
            base.__reversed__(self), last - start, last - stop, -step
        )

    def _from_items(
        self, items: collections.abc.Iterable[T]
    ) -> 'typing_extensions.Self':
        """
        Creates a deque of the same class and bound with the given items.

        The deque is allocated and filled by `collections.deque` itself.
        A subclass can require other arguments in its `__new__` or
        `__init__`, so neither of them is called. The instance attributes
        are copied instead. The bound is read through the `maxlen`
        descriptor of `collections.deque`, so a `maxlen` attribute that a
        subclass defines does not change it.

        Args:
            items (Iterable[T]): The items of the new deque.

        Returns:
            typing_extensions.Self: The new deque.
        """
        if type(self) is SliceableDeque:
            # This class defines neither `__new__`, `__init__` nor `maxlen`
            # and has no slots, only the instance dictionary.
            plain: typing.Any = SliceableDeque(items, self.maxlen)
            attributes: dict[str, typing.Any] = _DEQUE_DICT.__get__(self)
            if attributes:
                _DEQUE_DICT.__get__(plain).update(attributes)
            # Of this very class, so of the class of `self`.
            same: typing_extensions.Self = plain
            return same

        base: type[collections.deque[T]] = collections.deque
        allocate: typing.Any = base.__new__
        result: typing_extensions.Self = allocate(type(self))
        bound: int | None = base.maxlen.__get__(self)
        base.__init__(result, items, bound)
        _copy_attributes(self, result)
        return result

    def __eq__(self, other: object) -> bool:
        """
        Checks equality with another object, allowing for comparison with
        lists, tuples, sets and frozensets.

        A list or tuple is equal when it has the same items in the same
        order. A set or frozenset has no order and no duplicates, so the
        deque equals it when no item of the deque occurs twice and both
        hold the same items.

        Args:
            other (object): The object to compare with.

        Returns:
            bool: True if the objects are equal, False otherwise.

        Examples:
            >>> SliceableDeque([2, 1]) == {1, 2}
            True
            >>> SliceableDeque([1, 1, 2]) == {1, 2}
            False
        """
        if isinstance(other, list):
            return list(self) == other

        if type(self) is SliceableDeque:
            kind: type[typing.Any] = type(other)
            if kind is SliceableDeque or kind is collections.deque:
                # Neither a tuple nor a set, so `collections.deque`
                # compares, which `super()` reaches for this class itself.
                same: bool = _DEQUE_EQ(self, other)
                return same

        if isinstance(other, tuple):
            return tuple(self) == other
        elif isinstance(other, (set, frozenset)):
            # One pass over the deque for the items and their number. A
            # subclass can iterate over other items than it stores, and
            # hashing an item can change the deque.
            listed: list[T] = list(self)
            try:
                items: set[T] = set(listed)
            except TypeError:
                # An unhashable item cannot be in a set.
                return False

            return len(items) == len(listed) and items == other
        else:
            return super().__eq__(other)

    def __ne__(self, other: typing.Any) -> bool:
        """
        Checks inequality as the opposite of `__eq__`.

        `collections.deque` has its own `__ne__`, which does not know about
        the lists, tuples, sets and frozensets that `__eq__` accepts.

        Args:
            other (typing.Any): The object to compare with.

        Returns:
            bool: False if the objects are equal, True otherwise.
        """
        equal: typing.Any = self.__eq__(other)
        if equal is NotImplemented:
            return NotImplemented

        return not equal

    def __init_subclass__(cls, **kwargs: typing.Any) -> None:
        """
        Gives a subclass the writes by position it needs.

        `SliceableDeque` itself writes positions with the slots of
        `collections.deque`, which cost nothing over a plain deque. A
        subclass whose `__len__` reports another length than the deque
        stores, or with a deque base after `SliceableDeque` that has a
        write by position of its own, gets the writes of
        `_GUARDED_DEQUE_WRITES` instead, which count positions in the
        stored items and write with the methods of `collections.deque`
        itself. This is decided once, when the class is created: a
        `__len__` or a write given to a class later is not seen, and
        neither is a class created below a base whose `__init_subclass__`
        does not call that of the next class. A write that a class before
        `SliceableDeque` in the method resolution order defines, the
        subclass itself, a parent or a mixin, stays, and its `super()`
        reaches the next class after `SliceableDeque`.

        Args:
            **kwargs (typing.Any): Passed on to the next class.
        """
        super().__init_subclass__(**kwargs)
        cls._cooperative = _base_methods(
            cls, SliceableDeque, _COOPERATIVE_DEQUE_METHODS
        )
        if not _needs_guarded_writes(cls):
            return

        name: str
        write: object
        for name, write in _GUARDED_DEQUE_WRITES.items():
            # Only a write that comes from after `SliceableDeque` is
            # replaced, so that one of a class before it is still used.
            if _defining_class(cls, name) is _defining_class(
                cls, name, SliceableDeque
            ):
                type.__setattr__(cls, name, write)

    def pop(self, index: int = -1) -> T:
        """
        Removes and returns the item at the given index. Only supports the
        first and the last item, each by its positive and its negative
        index: 0 or `-len(self)`, and `len(self) - 1` or -1. The length is
        the number of items the deque stores, whatever a `__len__` of a
        subclass reports, and removed by the `pop` and `popleft` of
        `collections.deque` itself, whatever a deque base after this class
        defines.

        Args:
            index (int, optional): The index of the item to remove. Defaults to
            -1. Anything with an `__index__` method is accepted, as for a
            list.

        Returns:
            T: The removed item.

        Raises:
            IndexError: If the index is not that of the first or the last
                item, or if the deque is empty.
            TypeError: If the index is not an integer.

        Examples:
            >>> d = SliceableDeque([1, 2, 3, 4])
            >>> d.pop(0)
            1
            >>> d.pop()
            4
            >>> d.pop(-2)
            2
        """
        # An int is its own index, and reading it runs no code.
        position: int = index if type(index) is int else operator.index(index)
        # The first item and the default first, as 4.2.2 checked them,
        # without the length. The methods of `collections.deque` itself
        # remove the end that the index names, where a deque base after
        # this class could take another item with a method of its own.
        if position == 0:
            first: T = _DEQUE_POPLEFT(self)
            return first
        elif position == -1:
            last: T = _DEQUE_POP(self)
            return last

        # The length that the deque stores, not one that a `__len__` of a
        # subclass reports: an index of the first or the last item has to
        # address that item in the storage, which `popleft` and `pop`
        # remove.
        length: int = _DEQUE_LEN(self)
        if position == -length:
            front: T = _DEQUE_POPLEFT(self)
            return front
        elif position == length - 1:
            back: T = _DEQUE_POP(self)
            return back
        else:
            raise IndexError(
                'Only index 0 and the last index (`N-1` or `-1`) are supported'
            )


def _needs_guarded_writes(klass: type) -> bool:
    """
    Tells whether a deque class needs the writes of `_GUARDED_DEQUE_WRITES`.

    Args:
        klass (type): A subclass of `SliceableDeque`.

    Returns:
        bool: True when the class reports another `__len__` than the one
            of `collections.deque`, or when a class between
            `SliceableDeque` and `collections.deque` defines a write by
            position.
    """
    if not _takes_stored_length(klass):
        return True

    return any(
        _defining_class(klass, name, SliceableDeque) is not collections.deque
        for name in _GUARDED_DEQUE_WRITES
    )


def _stored_position(
    deque: 'SliceableDeque[typing.Any]', key: object
) -> int | None:
    """
    Returns the position that an index names in the stored items.

    Args:
        deque (SliceableDeque[typing.Any]): The deque.
        key (object): The index, read once, or an object that is no index.

    Returns:
        int | None: The position from the start, or None when no stored
            item has it or the key is no integer.
    """
    if type(key) is not int:
        return None

    stored: int = _DEQUE_LEN(deque)
    position: int = key + stored if key < 0 else key
    return position if 0 <= position < stored else None


def _writes_by_position(deque: 'SliceableDeque[typing.Any]') -> bool:
    """
    Tells whether the writes by position of `collections.deque` fit.

    They count a negative index from the length the class reports, and
    PyPy checks every position against it. That is the length the deque
    stores as long as the class takes `__len__` from `collections.deque`,
    which the namespaces of its method resolution order tell, whatever a
    metaclass reports, see `_takes_stored_length`. A class with a
    `__len__` of its own writes by rotating the stored items instead, with
    methods of `collections.deque` that read no length.

    Args:
        deque (SliceableDeque[typing.Any]): The deque.

    Returns:
        bool: True when the class reports the length it stores.
    """
    return _takes_stored_length(type(deque))


def _takes_stored_length(klass: type) -> bool:
    """
    Tells whether a deque class takes `__len__` from `collections.deque`.

    The method is found in the namespaces of the method resolution order,
    as the interpreter finds it for `len` of an instance, so a `__len__`
    that a metaclass provides, a data descriptor included, does not
    change the answer, see `_defining_class`.

    Args:
        klass (type): A subclass of `SliceableDeque`.

    Returns:
        bool: True when the `__len__` of the class is the one of
            `collections.deque`.
    """
    owner: type = _defining_class(klass, '__len__')
    return _class_namespace(owner)['__len__'] is _DEQUE_LEN


def _guarded_setitem(
    self: 'SliceableDeque[typing.Any]',
    index: typing.SupportsIndex | slice,
    value: object,
) -> None:
    """
    Stores a value at the position the index names, for a deque class
    that needs it, see `SliceableDeque.__init_subclass__`.

    The index is read once and a negative one counts from the number of
    items the deque stores, whatever a `__len__` of a subclass reports.
    The value is stored with the methods of `collections.deque` itself,
    whatever a deque base after this class defines, see
    `_writes_by_position`. An index that names no stored item, or a
    slice, which a deque cannot write, is refused by a plain empty
    deque, with the error the interpreter gives for a deque.

    Args:
        self (SliceableDeque[typing.Any]): The deque.
        index (typing.SupportsIndex | slice): The position to store at.
        value (object): The value to store.

    Raises:
        IndexError: If no stored item has the position.
        TypeError: If the index is not an integer.
    """
    key: object = (
        index
        if type(index) is int or type(index) is slice
        else _resolved_index(index)
    )
    if type(key) is int and _writes_by_position(self):
        # An int beyond the index size goes on below, so that it gets
        # the error of subscription instead of that of the method.
        try:
            _DEQUE_SETITEM(self, key, value)
        except OverflowError:
            pass
        else:
            return

    position: int | None = _stored_position(self, key)
    if position is None:
        empty: typing.Any = collections.deque[typing.Any]()
        empty[key] = value
    else:
        # The old item is kept until the items are back in order, as
        # `collections.deque` does, so that its finaliser, which may write
        # the deque, runs after the write.
        _DEQUE_ROTATE(self, -position)
        replaced: object = _DEQUE_POPLEFT(self)
        _DEQUE_APPENDLEFT(self, value)
        _DEQUE_ROTATE(self, position)
        del replaced


def _guarded_delitem(
    self: 'SliceableDeque[typing.Any]', index: typing.SupportsIndex | slice
) -> None:
    """
    Deletes the item at the position the index names.

    The position is found, and a slice refused, as for
    `_guarded_setitem`.

    Args:
        self (SliceableDeque[typing.Any]): The deque.
        index (typing.SupportsIndex | slice): The position to delete.

    Raises:
        IndexError: If no stored item has the position.
        TypeError: If the index is not an integer.
    """
    key: object = (
        index
        if type(index) is int or type(index) is slice
        else _resolved_index(index)
    )
    if type(key) is int and _writes_by_position(self):
        # As in `_guarded_setitem`.
        try:
            _DEQUE_DELITEM(self, key)
        except OverflowError:
            pass
        else:
            return

    position: int | None = _stored_position(self, key)
    if position is None:
        empty: typing.Any = collections.deque[typing.Any]()
        del empty[key]
    else:
        # As in `_guarded_setitem`, the item is kept until the items are
        # back in order.
        _DEQUE_ROTATE(self, -position)
        removed: object = _DEQUE_POPLEFT(self)
        _DEQUE_ROTATE(self, position)
        del removed


def _guarded_insert(
    self: 'SliceableDeque[typing.Any]',
    index: typing.SupportsIndex,
    value: object,
    /,
) -> None:
    """
    Inserts a value before the position the index names.

    As `collections.deque.insert`: a negative index counts from the end,
    and an index past either end inserts at that end. The ends are
    those of the items the deque stores, whatever a `__len__` of a
    subclass reports.

    Args:
        self (SliceableDeque[typing.Any]): The deque.
        index (typing.SupportsIndex): The position to insert before,
            read once.
        value (object): The value to insert.

    Raises:
        IndexError: If the deque is bounded and full.
        TypeError: If the index is not an integer.
    """
    if _writes_by_position(self):
        _DEQUE_INSERT(self, index, value)
        return

    position: int = operator.index(index)
    # An empty deque takes any position that fits the index size, so
    # this refuses a larger one as `collections.deque.insert` does.
    _DEQUE_INSERT(collections.deque(), position, value)
    stored: int = _DEQUE_LEN(self)
    bound: int | None = _DEQUE_MAXLEN.__get__(self)
    if bound is not None and stored >= bound:
        raise IndexError('deque already at its maximum size')

    if position < 0:
        position += stored
    position = min(max(position, 0), stored)
    _DEQUE_ROTATE(self, -position)
    _DEQUE_APPENDLEFT(self, value)
    _DEQUE_ROTATE(self, position)


#: The writes by position that a deque class gets when it needs them, see
#: `SliceableDeque.__init_subclass__`. `remove` compares the stored items
#: and reads no length, so the method of `collections.deque` itself does.
_GUARDED_DEQUE_WRITES: dict[str, object] = {
    '__setitem__': _guarded_setitem,
    '__delitem__': _guarded_delitem,
    'insert': _guarded_insert,
    'remove': vars(collections.deque)['remove'],
}


#: The descriptor of the instance dictionary of a `SliceableDeque`, which
#: has no slots, for copying its attributes to a slice, see `_from_items`.
_DEQUE_DICT: typing.Any = _CLASS_NAMESPACE.__get__(SliceableDeque, type)[
    '__dict__'
]


def _defines_no_slots(klass: type) -> bool:
    """
    Tells whether a class has no descriptor of a slot of its own.

    Such a descriptor is created with the class, for a name in its
    `__slots__`, and names the class as its `__objclass__`. A class without
    one when it is checked never gets one.

    Args:
        klass (type): The class to check.

    Returns:
        bool: True when the namespace holds no slot of the class itself.
    """
    return not any(
        type(member) is types.MemberDescriptorType
        and typing.cast(typing.Any, member).__objclass__ is klass
        for member in _class_namespace(klass).values()
    )


#: The live namespaces of the exact casted dictionaries, see
#: `CastedDictBase.copy`.
_CASTED_DICT_NAMESPACE: types.MappingProxyType[str, object] = (
    _CLASS_NAMESPACE.__get__(CastedDict, type)
)
_LAZY_CASTED_DICT_NAMESPACE: types.MappingProxyType[str, object] = (
    _CLASS_NAMESPACE.__get__(LazyCastedDict, type)
)


#: The identities of the classes that `_copy_attributes` can pass over:
#: the builtins and the classes of this module in the method resolution
#: order of the containers, none of which has a slot of its own.
_SLOTLESS_CLASSES: frozenset[int] = frozenset(
    id(klass)
    for klass in typing.cast(
        'tuple[type[typing.Any], ...]',
        (
            object,
            dict,
            list,
            collections.deque,
            abc.ABC,
            typing.Generic,
            CastedDictBase,
            CastedDict,
            LazyCastedDict,
            UniqueList,
            SliceableDeque,
        ),
    )
    if _defines_no_slots(klass)
)


if __name__ == '__main__':
    import doctest

    doctest.testmod()
