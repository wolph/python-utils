"""The label of a caller's value inside an error message of this package.

An error message names the value that was refused. Building that text must
not run code of the caller: a ``__repr__``, a ``__getattribute__``, a
property of a metaclass or a method of a ``tzinfo`` can raise, block or
change state, and its error would replace the one that is being reported.
The label is therefore built per type, from the stored state, read with the
builtin methods of the type and the descriptors of the class that defines
them, never through an attribute lookup on the value:

- ``None``, ``bool``, ``int``, ``float``, ``complex``, ``str``, ``bytes`` and
  ``bytearray``, subclasses included, through the method of the builtin
  type, such as ``int.__repr__(value)``. An int with more digits than
  ``sys.get_int_max_str_digits()`` allows, or than its default of 4300
  when it is switched off, is described by its size. Of a long ``str``,
  ``bytes`` or ``bytearray`` only the start that the label can show is
  written, with the quotes that the whole value gets.
- ``decimal.Decimal`` through ``Decimal.__str__`` as ``Decimal('...')``.
  Where that method is written in Python, as on PyPy, only an instance of
  ``Decimal`` itself is shown that way, written from its stored fields
  without any method of it or a context, when those hold the exact types
  that the module stores and an exponent of at most six digits (R13-A).
  A ``Decimal`` whose digits may not fit in a label is shown by its type,
  which its size tells before any digit is written.
- ``fractions.Fraction`` from its stored numerator and denominator, as
  ``Fraction(n, d)``.
- ``datetime.date``, ``datetime.time``, ``datetime.datetime`` and
  ``datetime.timedelta`` from their fields, read through the descriptors of
  the builtin classes and written as the builtin ``repr`` writes them. Where
  those descriptors are properties written in Python, as on PyPy, only an
  instance of the builtin class itself is shown that way. An attached
  ``tzinfo`` is never asked for anything: it is shown by its type, except
  ``datetime.timezone.utc`` and the other ``datetime.timezone`` instances,
  which are written from their stored offset and name.
- A class as ``<class 'module.name'>``.
- A list, tuple or dict, subclasses included, item by item with these
  rules, under one budget: two levels deep, eight items per container and
  200 characters in total. A container that is already being shown, or was
  shown once before, is ``[...]``, ``(...)`` or ``{...}``.
- Anything else, and any of the above whose rule fails, as
  ``<QualifiedName object>``, with the qualified name of its type read
  through the descriptor of ``type``, and ``<object>`` when even that fails.

Every part of a label whose length the caller decides, such as the name of
a class, of its module or of a ``datetime.timezone``, is read only as far
as the label has room for it, and gets ``...`` where it is cut.

No module is imported to show a value: a class of a module that was never
loaded has no instances to show.
"""

from __future__ import annotations

import collections.abc
import itertools
import operator
import sys
import types
import typing

# `_weakref` is built in and loaded at start up, `weakref` re-exports its
# `ref` and costs an import of its own. `contextlib` is not needed either.
from _weakref import ref as _weak_ref

if typing.TYPE_CHECKING:
    import weakref

#: The most levels of containers that are opened, counted from the value.
_MAX_DEPTH: int = 2
#: The most items of one container that are shown before ``...``.
_MAX_ITEMS: int = 8
#: The most characters of a label.
_MAX_LENGTH: int = 200
#: The characters that are kept free for the closing brackets and the
#: ``...`` marks of the containers that are open when the text is cut.
_RESERVE: int = 20
#: What stands for the rest of a container or a text that is left out.
_MORE: str = '...'

#: The descriptors of ``type`` that read a class without its metaclass.
_TYPE_NAME: typing.Any = type.__dict__['__name__']
_TYPE_QUALNAME: typing.Any = type.__dict__['__qualname__']
_TYPE_MODULE: typing.Any = type.__dict__['__module__']
_TYPE_MRO: typing.Any = type.__dict__['__mro__']
_TYPE_DICT: typing.Any = type.__dict__['__dict__']

#: A function that writes the stored value of one builtin type.
_Writer = collections.abc.Callable[[typing.Any], str]

#: The smallest int with more digits than the default limit of
#: ``sys.get_int_max_str_digits()`` allows, 4300.
_TOO_MANY_DIGITS: int = 10**4300
#: The bits of ``_TOO_MANY_DIGITS``: an int with more is larger still.
_TOO_MANY_DIGITS_BITS: int = _TOO_MANY_DIGITS.bit_length()

#: The digits that a ``Decimal`` of the module written in C holds in the
#: object itself: four words of 19 digits.
_INLINE_DECIMAL_DIGITS: int = 4 * 19
#: The exponents that the ``Decimal`` written in Python stores for its
#: special values: infinity, a quiet NaN and a signalling NaN.
_SPECIAL_EXPONENTS: tuple[str, ...] = ('F', 'n', 'N')
#: The largest exponent, up or down, of a ``Decimal`` written in Python
#: that a label writes: six digits (R13-A).
_MAX_DECIMAL_EXPONENT: int = 999_999

#: The quotes of each text type whose presence decides how ``repr`` quotes
#: the whole text.
_QUOTES: dict[type, tuple[object, object]] = {
    str: ("'", '"'),
    bytes: (b"'", b'"'),
    bytearray: (b"'", b'"'),
}


def _is_subclass(kind: type, base: type | None) -> bool:
    """Return whether ``kind`` is ``base`` or a subclass of it.

    ``type.__subclasscheck__`` walks the method resolution order of
    ``kind`` and asks no ``__subclasscheck__`` of a metaclass, such as the
    one of ``abc.ABCMeta`` that ``fractions.Fraction`` has.

    Args:
        kind: The type of a value.
        base: A builtin class, or ``None`` when its module is not loaded.

    Returns:
        ``True`` when ``kind`` derives from ``base``.
    """
    return base is not None and type.__subclasscheck__(base, kind)


def _loaded_class(module_name: str, class_name: str) -> type | None:
    """Return a class of a standard module that is loaded already.

    No module is imported, which could run an import hook. The name in
    the module can be rebound, so a caller that is about to read a value
    through the class checks it with ``_genuine`` first.

    Args:
        module_name: The name of the module, such as ``decimal``.
        class_name: The name of the class in that module.

    Returns:
        The class, or ``None`` when the module is not loaded.
    """
    module: object = sys.modules.get(module_name)
    if type(module) is not types.ModuleType:
        return None

    namespace: dict[str, object] = types.ModuleType.__getattribute__(
        module, '__dict__'
    )
    found: object = _exact_entry(namespace, class_name)
    return typing.cast(type, found) if issubclass(type(found), type) else None


def _exact_entry(namespace: dict[str, object], name: str) -> object:
    """Return the value of ``name`` in ``namespace`` when every key is a str.

    A lookup by name compares the name with each stored key of the same
    hash, and a key of a ``str`` subclass runs its own ``__eq__`` there
    (CVF-FINAL-01). Only a namespace whose keys are all exact ``str`` is
    asked. The types of the keys are read in C, which compares nothing.

    Args:
        namespace: The namespace of a module.
        name: The name to find.

    Returns:
        The value, or ``None`` when ``name`` is missing or a key is of
        another type than ``str``.
    """
    if not all(map(operator.is_, map(type, namespace), itertools.repeat(str))):
        return None

    return namespace.get(name)


def _named(kind: type, names: frozenset[str]) -> bool:
    """Tell whether a class in the order of ``kind`` has one of ``names``.

    The names are read through the descriptor of ``type`` and copied to
    their stored text, so neither a metaclass nor a ``str`` subclass name
    runs code. A class of a standard module is looked up in that module
    only for a value that passes, so a label of any other value reads no
    module namespace (CVF-FINAL-01).

    Args:
        kind: The type of a value.
        names: The names of the classes, such as ``Decimal``.

    Returns:
        Whether one of the classes has one of the names.
    """
    order: tuple[type, ...] = _TYPE_MRO.__get__(kind)
    stored: collections.abc.Iterator[str] = map(_TYPE_NAME.__get__, order)
    return not names.isdisjoint(map(str.__str__, stored))


#: The name of ``decimal.Decimal``, for ``_named``.
_DECIMAL_NAMES: frozenset[str] = frozenset({'Decimal'})
#: The classes that ``_fraction_slots`` recognised, by ``id``. Their
#: namespaces hold only exact ``str`` keys, which is checked once per
#: class: ``setattr`` on a class stores the name as an exact ``str``, so
#: only the namespace that a class was made with can hold another key. The
#: class is held by a weak reference and compared by identity only: a dict
#: keyed by the class would hash it through its metaclass (CVF-FINAL-01),
#: and a strong reference would keep every class alive, one per load of
#: ``fractions`` (PR85-R21-FRACTION-CACHE-LIFETIME). An entry goes with its
#: class, and the cache is emptied when it holds
#: ``_FRACTION_CLASSES_LIMIT`` classes.
_FRACTION_CLASSES: dict[int, weakref.ref[type]] = {}
_FRACTION_CLASSES_LIMIT: int = 16
#: The classes that ``_genuine`` accepted, by ``id``, with their order.
#: Only the few classes of the standard modules that labels read get in.
_GENUINE: dict[int, tuple[type, tuple[type, ...]]] = {}


def _genuine(found: type, class_name: str) -> bool:
    """Return whether ``found`` is the class it was looked up as.

    The name in the module can be rebound, such as ``datetime.date`` to a
    subclass of ``date`` with a ``year`` property of its own, which a
    label would then read as a field of the real class
    (PR85-R15-LABEL-CLASS-TRUST). So the class counts only when its
    qualified name is ``class_name`` and no class after it in its method
    resolution order has that name too, which rules out a subclass in its
    place under either name. The names are read through the descriptors
    of ``type``, so no code of a metaclass runs, and only when a value of
    the class is about to be read, so a label of any other value pays
    nothing for the check.

    Args:
        found: The class that ``_loaded_class`` returned.
        class_name: The name it was looked up by.

    Returns:
        Whether the class can be trusted as the class of the module.
    """
    order: tuple[type, ...] = _TYPE_MRO.__get__(found)
    # A class that passed keeps its order, so the answer stands as long as
    # the class and its order are the same objects. The key is the `id`,
    # since the hash of a class can be a hook of its metaclass.
    known: tuple[type, tuple[type, ...]] | None = _GENUINE.get(id(found))
    if known is not None and known[0] is found and known[1] is order:
        return True

    names: list[object] = list(map(_TYPE_QUALNAME.__get__, order))
    # Plain strings only, so the comparisons run no code of a subclass.
    if any(type(name) is not str for name in names):
        return False

    if names[0] != class_name or class_name in names[1:]:
        return False

    _GENUINE[id(found)] = found, order
    return True


#: The modules whose functions write the values of ``datetime`` and
#: ``decimal`` where they are written in Python, as on PyPy.
_DATETIME_MODULES: tuple[str, ...] = ('datetime', '_pydatetime')
_DECIMAL_MODULES: tuple[str, ...] = ('_pydecimal', 'decimal')
#: The native descriptors, with the descriptor of their ``__objclass__``,
#: the class whose objects they read. On PyPy the method and slot
#: descriptors of the builtin types are functions, which are judged by
#: their globals instead.
_NATIVE_KINDS: tuple[type, ...] = (
    types.GetSetDescriptorType,
    types.MemberDescriptorType,
    types.MethodDescriptorType,
    types.WrapperDescriptorType,
)
_FUNCTION_KIND: type = types.FunctionType
_NATIVE_OWNERS: tuple[tuple[type, typing.Any], ...] = tuple(
    (kind, kind.__dict__['__objclass__'])
    for kind in _NATIVE_KINDS
    if kind is not _FUNCTION_KIND
)
_PROPERTY_GETTER: typing.Any = property.__dict__['fget']
_FUNCTION_GLOBALS: typing.Any = types.FunctionType.__dict__['__globals__']


def _standard(found: object, owner: type, modules: tuple[str, ...]) -> bool:
    """Return whether ``found`` of ``owner`` is code of a standard module.

    A class of the right name can still be an unrelated class put in its
    place, whose field or method is code of the caller
    (PR85-R20-LABEL-CLASS-IDENTITY). An attribute counts when it is a
    native descriptor of ``owner`` itself, which reads the stored value,
    or a function, or the getter of a property, whose globals are the
    namespace of one of ``modules``. The types are compared by identity,
    so no hook of a metaclass runs.

    Args:
        found: An attribute, as the namespace of ``owner`` holds it.
        owner: The class whose namespace holds ``found``.
        modules: The names of the modules that may define it.

    Returns:
        Whether ``found`` can be read or called for a label.
    """
    kind: type = type(found)
    for native, objclass in _NATIVE_OWNERS:
        if kind is native:
            # A slot of `object`, such as its `__str__`, calls the
            # `__repr__` of the class, which can be code of the caller.
            return owner is not object and objclass.__get__(found) is owner

    if kind is property:
        found = _PROPERTY_GETTER.__get__(found)
    if type(found) is not types.FunctionType:
        return False

    namespace: object = _FUNCTION_GLOBALS.__get__(found)
    for name in modules:
        module: object = sys.modules.get(name)
        if type(module) is types.ModuleType and (
            types.ModuleType.__getattribute__(module, '__dict__') is namespace
        ):
            return True

    return False


#: The attributes that ``_standard_attribute`` found, by the ``id`` of the
#: class and the name, with the class and its order, which are compared by
#: identity, so the answer stands as long as both are the same objects.
_STANDARD_ATTRIBUTES: dict[
    tuple[int, str], tuple[type, tuple[type, ...], object]
] = {}


def _standard_attribute(
    base: type, name: str, modules: tuple[str, ...]
) -> typing.Any:
    """Return the attribute ``name`` of ``base`` when it is standard code.

    Only a namespace of exact ``str`` keys is asked, so no key of a ``str``
    subclass compares itself with ``name`` (CVF-FINAL-01).

    Args:
        base: A class of ``datetime`` or ``decimal``.
        name: The name of the attribute, such as ``year``.
        modules: The names of the modules that may define it.

    Returns:
        The attribute, from the first class in the order of ``base`` whose
        namespace holds it.

    Raises:
        TypeError: When no class holds it, or it is no code of the
            standard module, so the value is shown by its type.
    """
    order: tuple[type, ...] = _TYPE_MRO.__get__(base)
    key: tuple[int, str] = id(base), name
    known: tuple[type, tuple[type, ...], object] | None = (
        _STANDARD_ATTRIBUTES.get(key)
    )
    if known is not None and known[0] is base and known[1] is order:
        return known[2]

    for owner in order:
        namespace: collections.abc.Mapping[str, object] = _TYPE_DICT.__get__(
            owner
        )
        if not all(type(each) is str for each in namespace):
            break
        if name in namespace:
            found: object = namespace[name]
            if not _standard(found, owner, modules):
                break
            _STANDARD_ATTRIBUTES[key] = base, order, found
            return found

    raise TypeError(f'the {name} of a {_TYPE_NAME.__get__(base)} is unknown')


#: The flag of ``type.__flags__`` for a class made at run time, which
#: every class written in Python is, and a class of an extension module
#: that is built in as a static type is not.
_HEAP_TYPE: int = 1 << 9
_TYPE_FLAGS: typing.Any = type.__dict__['__flags__']


def _native_datetime(found: type) -> bool:
    """Return whether ``found`` can be the ``datetime`` class it is named.

    Where the module written in C is loaded, as on CPython, its classes
    are static types from 3.10 to 3.15, which no class written in Python
    can be. A class in their place that is made at run time is then not
    the real one, whatever its descriptors are: one can copy the globals
    of the module into a function of its own, or read its fields through
    slots of its own (PR85-R20-LABEL-CLASS-IDENTITY). Without that module,
    as on PyPy, the descriptors decide alone.

    Args:
        found: The class that ``_loaded_class`` returned for ``datetime``.

    Returns:
        Whether a label may read a value of the class.
    """
    native: object = sys.modules.get('_datetime')
    if type(native) is not types.ModuleType:
        return True

    return not _TYPE_FLAGS.__get__(found) & _HEAP_TYPE


def _cut(text: str, limit: int) -> str:
    """Return the start of ``text`` that a label has room for.

    Only the first ``limit + 1`` characters are copied, through the
    methods of ``str`` itself, so a long text is never copied in full and
    no method of a ``str`` subclass runs (PR4-R9-ERROR-05).

    Args:
        text: A ``str``, possibly of a subclass.
        limit: The characters that are left for it.

    Returns:
        A plain ``str``: ``text``, or its first ``limit`` characters and
        ``...`` when it is longer.
    """
    # `str.__getitem__` copies the stored text, where `str.__str__` calls
    # the `__len__` of a `str` subclass on PyPy (PR4-R9-ERROR-04).
    start: str = str.__getitem__(text, slice(0, limit + 1))
    if str.__len__(start) > limit:
        return str.__getitem__(start, slice(0, limit)) + _MORE

    return start


def _type_text(
    kind: type, descriptor: typing.Any, limit: int = _MAX_LENGTH
) -> str:
    """Return a name of ``kind`` through a descriptor of ``type``.

    Args:
        kind: A class.
        descriptor: ``type.__dict__['__name__']`` or the one for
            ``__qualname__``.
        limit: The characters that are left for the name.

    Returns:
        The name, cut as ``_cut`` does, as a plain ``str``, also when it is
        a ``str`` subclass.
    """
    return _cut(descriptor.__get__(kind), limit)


def type_label(value: object, limit: int = _MAX_LENGTH) -> str:
    """Return the label of ``value`` by its type alone.

    Args:
        value: Any value.
        limit: The characters that are left for the qualified name.

    Returns:
        ``<QualifiedName object>``, or ``<object>`` when the qualified name
        of the type cannot be read.

    >>> type_label(5)
    '<int object>'
    """
    try:
        return f'<{_type_text(type(value), _TYPE_QUALNAME, limit)} object>'
    except Exception:
        return '<object>'


def type_name(value: object) -> str:
    """Return the name of the type of ``value``, for an error message.

    Args:
        value: Any value.

    Returns:
        The ``__name__`` of the type, read without asking its metaclass
        and cut after 200 characters, or ``object`` when it cannot be read.

    >>> type_name(5.0)
    'float'
    """
    try:
        return _type_text(type(value), _TYPE_NAME)
    except Exception:
        return 'object'


def _int_text(value: int) -> str:
    """Return the digits of an int, or its size when it has too many.

    Args:
        value: An int, possibly of a subclass.

    Returns:
        The digits, or ``<int of N bits>``.
    """
    # The digits of an int without a limit take time that grows faster
    # than the int, for a text that the label cuts (PR85-R9-LABEL-BUDGET).
    # `int.bit_length` reads the stored size first, so only an int that
    # the limit can let through is copied (PR4-R9-ERROR-06). `int.__add__`
    # copies the stored number, where `int.__abs__` calls the `__int__` of
    # a subclass on PyPy.
    bits: int = int.bit_length(value)
    if bits <= _TOO_MANY_DIGITS_BITS:
        number: int = int.__add__(value, 0)
        if -_TOO_MANY_DIGITS < number < _TOO_MANY_DIGITS:
            try:
                return int.__repr__(value)
            except ValueError:
                pass

    return f'<int of {bits} bits>'


#: The builtin scalar types and how each writes a value it stores, in the
#: order in which they are tried. ``bool`` comes before ``int``.
_SCALARS: tuple[tuple[type, _Writer], ...] = (
    (bool, bool.__repr__),
    (int, _int_text),
    (float, float.__repr__),
    (complex, complex.__repr__),
    (str, str.__repr__),
    (bytes, bytes.__repr__),
    (bytearray, bytearray.__repr__),
)


def _start(base: type, value: object, limit: int) -> object:
    """Return ``value``, or a copy of its start when it is longer.

    The ``repr`` of every item has at least one character, so the ``repr``
    of the first ``limit + 1`` items is longer than ``limit`` and starts as
    the ``repr`` of the whole value does, as long as it is quoted in the
    same way. The quotes of the whole value that the start lacks are added
    at its end for that, where the label cuts them off.

    Args:
        base: ``str``, ``bytes`` or ``bytearray``.
        value: An instance of ``base``, possibly of a subclass.
        limit: The characters that are left for the label of ``value``.

    Returns:
        ``value``, or a new instance of ``base`` itself.
    """
    if base.__dict__['__len__'](value) <= limit + 1:
        return value

    contains: typing.Any = base.__dict__['__contains__']
    start: object = base.__dict__['__getitem__'](value, slice(0, limit + 1))
    for quote in _QUOTES[base]:
        if contains(value, quote) and not contains(start, quote):
            start = base.__dict__['__add__'](start, quote)

    return start


def _text(base: type, write: _Writer, value: object, limit: int) -> str:
    """Return the ``repr`` of a text, written as far as the label shows it.

    Args:
        base: ``str``, ``bytes`` or ``bytearray``.
        write: The ``repr`` of ``base``.
        value: An instance of ``base``, possibly of a subclass.
        limit: The characters that are left for the label of ``value``.

    Returns:
        The ``repr`` of ``value``, or a text that starts with its first
        ``limit`` characters and is longer.
    """
    start: object = _start(base, value, limit)
    if base is not bytearray or type(value) is bytearray:
        return write(start)

    # The `repr` of a subclass starts with the whole name of the subclass,
    # so a copy of `bytearray` itself is written and the name is cut
    # first (PR4-R9-ERROR-05).
    if start is value:
        start = bytearray.__dict__['__getitem__'](value, slice(None))
    name: str = _type_text(type(value), _TYPE_NAME, limit)
    return name + write(start)[len('bytearray') :]


def _class_text(value: type, limit: int) -> str:
    """Return ``<class 'module.name'>`` for a class.

    Args:
        value: A class.
        limit: The characters that are left for the label.

    Returns:
        The text that ``type.__repr__`` gives, built from the stored module
        and qualified name, each cut as ``_cut`` does.
    """
    qualname: str = _type_text(value, _TYPE_QUALNAME, limit)
    module: object = _TYPE_MODULE.__get__(value)
    # The type decides, as `isinstance` would run a `__class__` property
    # of the stored object (PR85-R9-ERROR-HOOK).
    if issubclass(type(module), str):
        text: str = _cut(typing.cast(str, module), limit)
        if text != 'builtins':
            qualname = f'{text}.{qualname}'

    return f"<class '{qualname}'>"


def _native_decimal_digits(
    value: object, kind: type, decimal_class: type
) -> int:
    """Return the most digits that a native ``Decimal`` can hold.

    ``Decimal.__sizeof__`` of the module written in C counts the words of
    the coefficient that do not fit in the object itself, and a word holds
    19 digits in 8 bytes, or 9 in 4. Nothing is written for it.

    Args:
        value: A ``Decimal``, possibly of a subclass.
        kind: The type of ``value``.
        decimal_class: ``decimal.Decimal``.

    Returns:
        An upper bound of the number of digits.
    """
    size: int = _standard_attribute(
        decimal_class, '__sizeof__', _DECIMAL_MODULES
    )(value)
    extra: int = size - type.__dict__['__basicsize__'].__get__(kind)
    if extra <= 0:
        return _INLINE_DECIMAL_DIGITS

    return (extra * 19 + 7) // 8


def _python_decimal_fields(
    value: object, decimal_class: type
) -> tuple[int, str, int | str, bool]:
    """Return the sign, digits, exponent and flag of a Python ``Decimal``.

    The module written in Python keeps the sign and the exponent of a
    tuple as they are given, and a slot that is set directly can hold
    anything (PR85-R10-DECIMAL-01). The slots are read through their
    descriptors, which run no code of the value, and are used only when
    they hold the exact builtin types that the module stores itself, an
    ``int`` sign of 0 or 1, ``str`` digits within the label, a ``bool``
    flag and an ``int`` exponent of at most six digits, or the text of a
    special value (R13-A).

    Args:
        value: A ``Decimal`` of the module written in Python, of the exact
            class.
        decimal_class: ``decimal.Decimal`` of that module.

    Returns:
        The four fields.

    Raises:
        TypeError: When a slot holds another type or an unknown value, or
            when the digits or the exponent are too long for a label
            (PR4-R9-ERROR-05).
    """
    sign, digits, exponent, special = (
        _standard_attribute(decimal_class, name, _DECIMAL_MODULES).__get__(
            value
        )
        for name in ('_sign', '_int', '_exp', '_is_special')
    )
    if type(sign) is not int or type(digits) is not str:
        raise TypeError('a Decimal with a sign or digits of another type')
    if type(special) is not bool or sign not in (0, 1):
        raise TypeError('a Decimal with an unknown sign or flag')
    if special:
        if type(exponent) is not str or exponent not in _SPECIAL_EXPONENTS:
            raise TypeError('a special Decimal with an unknown exponent')
    elif type(exponent) is not int or not (
        -_MAX_DECIMAL_EXPONENT <= exponent <= _MAX_DECIMAL_EXPONENT
    ):
        raise TypeError('a Decimal with an exponent of more than six digits')

    if len(digits) > _MAX_LENGTH:
        raise TypeError('a Decimal with more digits than a label')

    return sign, digits, exponent, special


def _python_decimal_text(
    sign: int, digits: str, exponent: int | str, special: bool
) -> str:
    """Write the fields of a ``Decimal`` as ``Decimal.__str__`` does.

    This is the rule of ``Decimal.__str__`` written in Python, with the
    capital ``E`` of the default context: positional for an exponent of
    at most 0 and fewer than six leading zeros, scientific otherwise.

    Args:
        sign: 0, or 1 for a negative value.
        digits: The digits of the coefficient, or the payload of a NaN.
        exponent: The exponent, or ``'F'``, ``'n'`` or ``'N'`` for
            infinity, a quiet and a signalling NaN.
        special: Whether the value is infinity or a NaN.

    Returns:
        The text.
    """
    text: str = '-' if sign else ''
    if special:
        names: dict[object, str] = {'F': 'Infinity', 'n': 'NaN', 'N': 'sNaN'}
        payload: str = '' if exponent == 'F' else digits
        return text + names[exponent] + payload

    number: int = typing.cast(int, exponent)
    left: int = number + len(digits)
    dot: int = left if number <= 0 and left > -6 else 1
    if dot <= 0:
        text += '0.' + '0' * -dot + digits
    elif dot >= len(digits):
        text += digits + '0' * (dot - len(digits))
    else:
        text += digits[:dot] + '.' + digits[dot:]
    if left != dot:
        text += f'E{left - dot:+d}'
    return text


def _decimal_text(value: object, kind: type, decimal_class: type) -> str:
    """Return ``Decimal('...')`` for a ``Decimal``.

    Args:
        value: A ``Decimal``, possibly of a subclass.
        kind: The type of ``value``.
        decimal_class: ``decimal.Decimal``.

    Returns:
        The text that the builtin ``repr`` gives.

    Raises:
        TypeError: When ``Decimal`` is written in Python and ``value`` is
            of a subclass, or its fields are outside the rule of
            ``_python_decimal_fields``, or when the digits of ``value``
            may not fit in a label. A ``Decimal`` cannot be written in
            part, and its whole text could be far longer than the label
            (PR4-R9-ERROR-05).
    """
    # Only a native `__str__` of the class itself is called. Any other one,
    # a function of the module written in Python as well as one that is
    # no code of the module, leaves the stored fields, which are read only
    # through descriptors of the module (PR85-R20-LABEL-CLASS-IDENTITY).
    write: object = None
    try:  # noqa: SIM105 - `contextlib.suppress` would bring back the import removed here
        write = _standard_attribute(decimal_class, '__str__', _DECIMAL_MODULES)
    except TypeError:
        # No native `__str__` of the class is found, so `write` stays `None`.
        pass
    if write is not None and type(write) is not types.FunctionType:
        if _native_decimal_digits(value, kind, decimal_class) > _MAX_LENGTH:
            raise TypeError('a Decimal with more digits than a label')

        native: typing.Any = write
        return f"Decimal('{native(value)}')"

    # The module written in Python: no method of it runs and no context is
    # read or made, the label is written from the stored fields (R13-A).
    if kind is not decimal_class:
        raise TypeError('a Decimal subclass is shown by its type')

    fields: tuple[int, str, int | str, bool] = _python_decimal_fields(
        value, decimal_class
    )
    return f"Decimal('{_python_decimal_text(*fields)}')"


def _known_fraction_class(klass: type) -> bool:
    """Tell whether ``_fraction_slots`` recognised ``klass`` before.

    Args:
        klass: A class named ``Fraction``.

    Returns:
        Whether ``_FRACTION_CLASSES`` holds a reference to ``klass``.
    """
    reference: weakref.ref[type] | None = _FRACTION_CLASSES.get(id(klass))
    return reference is not None and reference() is klass


def _remember_fraction_class(klass: type) -> None:
    """Keep ``klass`` in ``_FRACTION_CLASSES`` for as long as it lives.

    Args:
        klass: A class that ``_fraction_slots`` recognised.
    """
    key: int = id(klass)

    # The reference lives only in the cache, so its callback finds it
    # there, unless the cache was emptied, which drops the reference and
    # its callback with it.
    def forget(reference: weakref.ref[type]) -> None:
        _FRACTION_CLASSES.pop(key, None)

    if len(_FRACTION_CLASSES) >= _FRACTION_CLASSES_LIMIT:
        _FRACTION_CLASSES.clear()
    _FRACTION_CLASSES[key] = _weak_ref(klass, forget)


def _fraction_slots(kind: type) -> tuple[typing.Any, typing.Any] | None:
    """Return the slots of the ``Fraction`` class among the bases of ``kind``.

    A ``Fraction`` is recognised by the class that defines it, one in a
    module named ``fractions`` with the slot descriptors ``_numerator``
    and ``_denominator``, of any load of that module, never by identity
    with the class in ``sys.modules['fractions']`` (R13-B). Only the
    method resolution order and the namespaces of its classes are read,
    through the descriptors of ``type``, so no code of a metaclass runs
    (R13-C). Only a class named ``Fraction`` whose namespace has exact
    ``str`` keys is asked, so no key of a ``str`` subclass compares itself
    with the names that are looked up (CVF-FINAL-01).

    Args:
        kind: The type of a value.

    Returns:
        The two slot descriptors, or ``None`` when ``kind`` is no
        ``Fraction``.
    """
    order: tuple[type, ...] = _TYPE_MRO.__get__(kind)
    for klass in order:
        # The name is compared with the method of ``str``, which a ``str``
        # subclass cannot override, before any namespace is read.
        if not str.__eq__(_TYPE_NAME.__get__(klass), 'Fraction'):
            continue

        namespace: collections.abc.Mapping[str, object] = _TYPE_DICT.__get__(
            klass
        )
        # A lookup compares the name with each stored key of the same hash,
        # so only a namespace of exact ``str`` keys is asked (CVF-FINAL-01).
        known: bool = _known_fraction_class(klass)
        if not known and not all(type(key) is str for key in namespace):
            continue

        module: object = namespace.get('__module__')
        if type(module) is not str or not str.__eq__(module, 'fractions'):
            continue
        numerator: object = namespace.get('_numerator')
        denominator: object = namespace.get('_denominator')
        if (
            type(numerator) is types.MemberDescriptorType
            and type(denominator) is types.MemberDescriptorType
        ):
            if not known:
                _remember_fraction_class(klass)
            return numerator, denominator

    return None


def _fraction_text(value: object, slots: tuple[typing.Any, typing.Any]) -> str:
    """Return ``Fraction(n, d)`` from the stored numerator and denominator.

    Args:
        value: A ``Fraction``, possibly of a subclass.
        slots: The slot descriptors of the numerator and the denominator.

    Returns:
        The text of the fraction.
    """
    numerator: int = slots[0].__get__(value)
    denominator: int = slots[1].__get__(value)
    return f'Fraction({_int_text(numerator)}, {_int_text(denominator)})'


#: The ``datetime`` classes that are written from their fields, with a
#: subclass before its base, and a field of each.
_DATETIME_CLASSES: dict[str, str] = {
    'datetime': 'year',
    'date': 'year',
    'time': 'hour',
    'timedelta': 'days',
}
#: The names of those classes, for ``_named``.
_DATETIME_NAMES: frozenset[str] = frozenset(_DATETIME_CLASSES)


def _datetime_descriptor(base: type, name: str) -> typing.Any:
    """Return the descriptor of the field ``name`` of a ``datetime`` class.

    Args:
        base: A class of ``datetime``.
        name: The name of the field, such as ``year``.

    Returns:
        The descriptor, from the first class in the order of ``base`` that
        defines it.

    Raises:
        TypeError: When it is no code of the module
            (PR85-R20-LABEL-CLASS-IDENTITY).
    """
    return _standard_attribute(base, name, _DATETIME_MODULES)


def _datetime_field(base: type, value: object, name: str) -> object:
    """Read the field ``name`` through the descriptor of a ``datetime`` class.

    Args:
        base: The ``datetime`` class that ``value`` derives from.
        value: The instance.
        name: The name of the field, such as ``year``.

    Returns:
        The stored value of the field.
    """
    return _datetime_descriptor(base, name).__get__(value, base)


def _datetime_number(base: type, value: object, name: str) -> int:
    """Read a numeric field of a ``datetime`` value as a plain int.

    The module written in Python, as on PyPy, stores an int subclass as
    the ``fold`` unchanged, whose ``__bool__`` and ``__eq__`` are hooks of
    the caller. The copy through ``int.__add__`` runs none of them
    (PR4-R9-ERROR-05).

    Args:
        base: The ``datetime`` class that ``value`` derives from.
        value: The instance.
        name: The name of the field, such as ``fold``.

    Returns:
        The stored number.

    Raises:
        TypeError: When the field is not an int.
    """
    field: object = _datetime_field(base, value, name)
    if not issubclass(type(field), int):
        raise TypeError(f'the {name} of a datetime value is not an int')

    return int.__add__(typing.cast(int, field), 0)


def _numbers(values: list[object]) -> str:
    """Return the ints of a ``datetime`` repr, separated by commas.

    Args:
        values: Fields that are ints.

    Returns:
        The digits of each, as ``int.__repr__`` writes them, which raises
        ``TypeError`` for a value that is not an int.
    """
    return ', '.join(_int_text(typing.cast(int, item)) for item in values)


def _tzinfo_text(tzinfo: object, limit: int) -> str:
    """Return the text of an attached ``tzinfo``, without asking it.

    Args:
        tzinfo: The ``tzinfo`` of a ``time`` or a ``datetime``.
        limit: The characters that are left for the label, which bounds
            the name of a type or of a timezone.

    Returns:
        ``datetime.timezone.utc``, ``datetime.timezone(offset[, name])``
        for another ``datetime.timezone``, and the label by type for any
        other ``tzinfo``.
    """
    timezone_class: type | None = _loaded_class('datetime', 'timezone')
    if (
        type(tzinfo) is not timezone_class
        or not _genuine(typing.cast(type, timezone_class), 'timezone')
        or not _native_datetime(typing.cast(type, timezone_class))
    ):
        return type_label(tzinfo, limit)
    if tzinfo is typing.cast(type, timezone_class).__dict__['utc']:
        return 'datetime.timezone.utc'

    # The offset and the name as they were given, of which the name is
    # left out when there was none. The exact class asks no subclass.
    exact: type = typing.cast(type, timezone_class)
    try:
        arguments: typing.Any = _standard_attribute(
            exact, '__getinitargs__', _DATETIME_MODULES
        )
    except TypeError:
        return type_label(tzinfo, limit)
    stored: tuple[object, ...] = arguments(tzinfo)
    offset: object = stored[0]
    texts: list[str] = [type_label(offset, limit)]
    if type(offset) is _loaded_class('datetime', 'timedelta'):
        texts[0] = typing.cast(
            str, _datetime_text(offset, type(offset), limit)
        )

    # Only the start of a long name is written (PR4-R9-ERROR-05).
    texts += [_text(str, str.__repr__, name, limit) for name in stored[1:]]
    return f'datetime.timezone({", ".join(texts)})'


def _time_fields(
    base: type, value: object, fold_first: bool, limit: int
) -> tuple[list[object], str]:
    """Return the shown time fields and the keywords of a time or datetime.

    Args:
        base: ``datetime.time`` or ``datetime.datetime``.
        value: The instance.
        fold_first: Whether ``fold`` comes before ``tzinfo``, as in the
            ``repr`` of a ``datetime`` of the module written in C. Its
            ``time`` and the module written in Python put it after.
        limit: The characters that are left for the label.

    Returns:
        The hour and minute, with the second when it or the microsecond
        is not 0 and the microsecond when it is not 0, and the text of the
        ``tzinfo`` and ``fold`` keywords where they apply.
    """
    second: int = _datetime_number(base, value, 'second')
    microsecond: int = _datetime_number(base, value, 'microsecond')
    fields: list[object] = [
        _datetime_number(base, value, 'hour'),
        _datetime_number(base, value, 'minute'),
    ]
    if microsecond:
        fields += [second, microsecond]
    elif second:
        fields.append(second)

    keywords: list[str] = []
    tzinfo: object = _datetime_field(base, value, 'tzinfo')
    if tzinfo is not None:
        keywords.append(f', tzinfo={_tzinfo_text(tzinfo, limit)}')
    if _datetime_number(base, value, 'fold'):
        keywords.insert(0 if fold_first else len(keywords), ', fold=1')

    return fields, ''.join(keywords)


def _timedelta_arguments(base: type, value: object) -> str:
    """Return the arguments of the ``repr`` of a ``timedelta``.

    Args:
        base: ``datetime.timedelta``.
        value: The instance.

    Returns:
        ``days=``, ``seconds=`` and ``microseconds=`` for each that is not
        0, or ``0``.
    """
    arguments: list[str] = []
    for name in ('days', 'seconds', 'microseconds'):
        amount: int = _datetime_number(base, value, name)
        if amount:
            arguments.append(f'{name}={_numbers([amount])}')

    return ', '.join(arguments) or '0'


def _datetime_text(value: object, kind: type, limit: int) -> str | None:
    """Return the text of a ``datetime`` value as the builtin ``repr`` has it.

    Args:
        value: Any value.
        kind: The type of ``value``.
        limit: The characters that are left for the label, which bounds
            the name of a subclass and of an attached ``tzinfo``.

    Returns:
        The text, or ``None`` when ``value`` is not a ``date``, ``time``,
        ``datetime`` or ``timedelta``.

    Raises:
        TypeError: When the fields are properties written in Python and
            ``value`` is of a subclass, which could intercept them.
    """
    if not _named(kind, _DATETIME_NAMES):
        return None

    base: type | None = None
    name: str = ''
    for name in _DATETIME_CLASSES:
        base = _loaded_class('datetime', name)
        if _is_subclass(kind, base):
            break
    else:
        return None

    if not _genuine(typing.cast(type, base), name) or not _native_datetime(
        typing.cast(type, base)
    ):
        return None

    base = typing.cast(type, base)
    # Native descriptors read the stored field. A property written in
    # Python reads it through the instance, which a subclass can intercept.
    native: bool = issubclass(
        type(_datetime_descriptor(base, _DATETIME_CLASSES[name])),
        (types.GetSetDescriptorType, types.MemberDescriptorType),
    )
    if not native and kind is not base:
        raise TypeError('a datetime subclass can intercept its fields')

    prefix: str = (
        f'datetime.{name}'
        if kind is base
        else _type_text(kind, _TYPE_NAME, limit)
    )
    if name == 'timedelta':
        return f'{prefix}({_timedelta_arguments(base, value)})'

    fields: list[object] = []
    keywords: str = ''
    if name != 'time':
        fields = [
            _datetime_number(base, value, field)
            for field in ('year', 'month', 'day')
        ]
    if name != 'date':
        time_fields, keywords = _time_fields(
            base, value, native and name == 'datetime', limit
        )
        fields += time_fields

    return f'{prefix}({_numbers(fields)}{keywords})'


class _Labeller:
    """Build one label, under one budget for its length and depth.

    Attributes:
        used: The characters of the label so far.
        seen: The ``id`` of every container that was opened.
    """

    def __init__(self) -> None:
        """Start with an empty budget."""
        self.used: int = 0
        self.seen: set[int] = set()

    def left(self) -> int:
        """Return the characters that are left of the budget."""
        return max(_MAX_LENGTH - _RESERVE - self.used, 0)

    def take(self, text: str) -> str:
        """Count ``text`` against the budget, cut to what is left of it.

        Args:
            text: The label of one scalar value.

        Returns:
            ``text``, or its start followed by ``...``.
        """
        left: int = self.left()
        if len(text) > left:
            text = text[:left] + _MORE

        self.used += len(text)
        return text

    def label(self, value: object, depth: int) -> str:
        """Return the label of ``value``, counted against the budget.

        Args:
            value: Any value.
            depth: The number of containers around ``value``.

        Returns:
            The label. A rule that fails gives the label by type.
        """
        left: int = self.left()
        if not left:
            # Any label is cut to `...` now, so nothing is read or written
            # for it (PR85-R9-LABEL-BUDGET).
            return self.take(_MORE)

        try:
            text: str | None = self.container(value, depth)
            if text is not None:
                return text

            return self.take(self.scalar(value, left))
        except Exception:
            return self.take(type_label(value, left))

    def scalar(self, value: object, limit: int) -> str:
        """Return the label of a value that is not a container.

        Args:
            value: Any value that is not a list, tuple or dict.
            limit: The characters that are left for the label.

        Returns:
            The label, before the budget.
        """
        kind: type = type(value)
        if value is None:
            return 'None'

        for base, write in _SCALARS:
            if _is_subclass(kind, base):
                if base in _QUOTES:
                    return _text(base, write, value, limit)

                return write(value)

        if _is_subclass(kind, type):
            return _class_text(typing.cast(type, value), limit)

        decimal_class: type | None = (
            _loaded_class('decimal', 'Decimal')
            if _named(kind, _DECIMAL_NAMES)
            else None
        )
        if _is_subclass(kind, decimal_class) and _genuine(
            typing.cast(type, decimal_class), 'Decimal'
        ):
            return _decimal_text(value, kind, typing.cast(type, decimal_class))

        slots: tuple[typing.Any, typing.Any] | None = _fraction_slots(kind)
        if slots is not None:
            return _fraction_text(value, slots)

        text: str | None = _datetime_text(value, kind, limit)
        if text is not None:
            return text

        return type_label(value, limit)

    def container(self, value: object, depth: int) -> str | None:
        """Return the label of a list, tuple or dict, item by item.

        Args:
            value: Any value.
            depth: The number of containers around ``value``.

        Returns:
            The label, or ``None`` when ``value`` is not such a container.
        """
        kind: type = type(value)
        items: list[str] | None = None
        brackets: str
        if _is_subclass(kind, dict):
            brackets = '{}'
        elif _is_subclass(kind, list):
            brackets = '[]'
        elif _is_subclass(kind, tuple):
            brackets = '()'
        else:
            return None

        marker: str = brackets[0] + _MORE + brackets[1]
        if (
            depth >= _MAX_DEPTH
            or id(value) in self.seen
            or self.used >= _MAX_LENGTH - _RESERVE
        ):
            return self.take(marker)

        self.seen.add(id(value))
        self.used += 1
        if brackets == '{}':
            # A string cast: subscripting `dict` at run time imports a
            # helper on PyPy through any import hook of the caller
            # (PR4-R9-11).
            items = self.pairs(
                typing.cast('dict[object, object]', value), depth
            )
        else:
            items = self.sequence(
                typing.cast(collections.abc.Sequence[object], value),
                kind,
                depth,
            )

        text: str = brackets[0] + ', '.join(items)
        if brackets == '()' and len(items) == 1:
            text += ','

        self.used += 1
        return text + brackets[1]

    def has_room(self, index: int) -> bool:
        """Return whether item ``index`` of a container is shown.

        Args:
            index: The position of the item.

        Returns:
            ``False`` once the container showed its last item or the
            budget is used up, and ``...`` stands for the rest.
        """
        return index < _MAX_ITEMS and self.used < _MAX_LENGTH - _RESERVE

    def sequence(
        self,
        value: collections.abc.Sequence[object],
        kind: type,
        depth: int,
    ) -> list[str]:
        """Return the labels of the items of a list or a tuple.

        Args:
            value: The list or tuple, possibly of a subclass.
            kind: The type of ``value``.
            depth: The number of containers around ``value``.

        Returns:
            One label per item that fits, and ``...`` for the rest.
        """
        # The slot wrappers of the builtin type, not the methods of `kind`.
        base: type = list if _is_subclass(kind, list) else tuple
        length: collections.abc.Callable[[object], int] = base.__dict__[
            '__len__'
        ]
        item_at: collections.abc.Callable[[object, int], object] = (
            base.__dict__['__getitem__']
        )

        items: list[str] = []
        for index in range(length(value)):
            if not self.has_room(index):
                items.append(_MORE)
                break

            item: object = item_at(value, index)
            items.append(self.label(item, depth + 1))
            self.used += 2

        return items

    def pairs(self, value: dict[object, object], depth: int) -> list[str]:
        """Return the labels of the items of a dict, as ``key: value``.

        Args:
            value: The dict, possibly of a subclass.
            depth: The number of containers around ``value``.

        Returns:
            One label per item that fits, and ``...`` for the rest.
        """
        entries: collections.abc.Iterable[tuple[object, object]] = (
            dict.__dict__['items'](value)
        )
        items: list[str] = []
        for index, (key, item) in enumerate(entries):
            if not self.has_room(index):
                items.append(_MORE)
                break

            key_text: str = self.label(key, depth + 1)
            self.used += 2
            items.append(f'{key_text}: {self.label(item, depth + 1)}')
            self.used += 2

        return items


def shown(value: object) -> str:
    """Return the label of ``value`` for an error message.

    No code of the caller runs: see the module for the rule of each type.

    Args:
        value: The value that the message is about.

    Returns:
        The label, at most about 200 characters long.

    >>> shown(5), shown('5'), shown([1, '2'])
    ('5', "'5'", "[1, '2']")
    >>> shown(10**5000)
    '<int of 16610 bits>'
    """
    return _Labeller().label(value, 0)
