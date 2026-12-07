"""Tests for ``python_utils._shown``, the label of a value in an error.

The label is built without running code of the caller (R1, R9-ERROR-01).
The hostile values below record every hook that is called on them and
raise from it, and each test checks that the record stays empty.
"""

import _pydecimal
import collections.abc
import contextlib
import datetime
import decimal
import fractions
import gc
import importlib.util
import sys
import types
import typing
import weakref

import pytest

from _python_utils_tests import colliding, int_digits
from _python_utils_tests.int_copies import record_int_copies
from python_utils import _shown, exceptions

shown = _shown.shown

#: The hooks that a hostile value records and raises from.
HOOKS: tuple[str, ...] = (
    '__getattribute__',
    '__getattr__',
    '__repr__',
    '__str__',
    '__format__',
    '__eq__',
    '__hash__',
    '__len__',
    '__iter__',
    '__getitem__',
    '__float__',
    '__index__',
    '__int__',
    '__bytes__',
    'bit_length',
    'items',
    'keys',
    'utcoffset',
    'tzname',
    'dst',
)


class Calls:
    """The hooks that were called, and whether they raise yet.

    A hostile value is created first and armed after, so that its own
    construction may use its hooks.
    """

    def __init__(self) -> None:
        """Start unarmed, with no calls."""
        self.armed: bool = False
        self.names: list[str] = []


def hostile(
    base: type, calls: Calls, name: str = 'Hostile', **extra: object
) -> type:
    """Return a subclass of ``base`` whose hooks record and raise.

    Args:
        base: The class to derive from.
        calls: Where the calls are recorded.
        name: The name of the new class.
        **extra: More class attributes.

    Returns:
        The new class.
    """

    def hook(hook_name: str) -> typing.Any:
        """Return a hook that records ``hook_name`` once armed."""
        original: typing.Any = getattr(base, hook_name, None)

        def run(self: object, *args: object, **kwargs: object) -> object:
            if calls.armed:
                calls.names.append(hook_name)
                raise RuntimeError(f'hook {hook_name} was called')

            if original is None:
                raise AttributeError(hook_name)
            return original(self, *args, **kwargs)

        return run

    namespace: dict[str, object] = {name: hook(name) for name in HOOKS}
    namespace.update(extra)
    return type(name, (base,), namespace)


@pytest.fixture
def calls() -> Calls:
    """Return a fresh record of calls."""
    return Calls()


#: Builtin values whose label is their ``repr`` on every interpreter.
TZ: datetime.timezone = datetime.timezone(datetime.timedelta(hours=1), 'X')
PLAIN: list[object] = [
    None,
    True,
    False,
    5,
    -3,
    1.5,
    float('nan'),
    1j,
    'x',
    "a'b",
    b'y',
    bytearray(b'z'),
    decimal.Decimal('1.5'),
    decimal.Decimal('-sNaN'),
    fractions.Fraction(-1, 3),
    datetime.date(2000, 1, 2),
    datetime.datetime(2000, 1, 2, 3, 4, 5, 6, tzinfo=TZ, fold=1),
    datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone.utc),
    datetime.datetime(2000, 1, 2, 3, 4, 0, 7),
    datetime.datetime(2000, 1, 2, 3, 4, 8),
    datetime.time(1, 2),
    datetime.time(
        1,
        2,
        3,
        4,
        tzinfo=datetime.timezone(datetime.timedelta(hours=-1)),
        fold=1,
    ),
    datetime.timedelta(0),
    datetime.timedelta(-1, 5),
    datetime.timedelta(microseconds=1),
    int,
    datetime.datetime,
    Calls,
    [1, [2]],
    (1,),
    (),
    [],
    {},
    {1: 'a'},
    ('a', 2.5, None),
]


@pytest.mark.parametrize('value', PLAIN, ids=repr)
def test_builtin_values_keep_their_repr(value: object) -> None:
    """Show a builtin value as its ``repr`` shows it (R1)."""
    assert shown(value) == repr(value)


def test_int_beyond_the_digit_limit() -> None:
    """Describe an int with too many digits by its size."""
    assert shown(10**5000) == '<int of 16610 bits>'


def test_int_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Read an int subclass through ``int`` itself (PR4-R8-05).

    The formatter caught the error of the ``repr``, then called the
    overridden ``bit_length`` and leaked its error.
    """
    number: type = hostile(int, calls)
    small: object = number(5)
    huge: object = number(10**5000)
    calls.armed = True
    assert shown(small) == '5'
    assert shown(huge) == '<int of 16610 bits>'
    assert calls.names == []


@pytest.mark.parametrize(
    ('base', 'value', 'expected'),
    [
        (float, 2.5, '2.5'),
        (complex, 1j, '1j'),
        (str, 'spam', "'spam'"),
        (bytes, b'spam', "b'spam'"),
    ],
)
def test_scalar_subclass_whose_hooks_raise(
    calls: Calls, base: type, value: object, expected: str
) -> None:
    """Show the stored value of a subclass of a builtin scalar (R1)."""
    instance: object = hostile(base, calls)(value)
    calls.armed = True
    assert shown(instance) == expected
    assert calls.names == []


def test_bytearray_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Show a bytearray subclass as the builtin ``repr`` does (R1)."""
    instance: object = hostile(bytearray, calls, 'Buffer')(b'spam')
    calls.armed = True
    assert shown(instance) == "Buffer(b'spam')"
    assert calls.names == []


def test_decimal_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Show a Decimal subclass only where ``Decimal`` is native (R1).

    Where ``Decimal.__str__`` is written in Python, as on PyPy, it reads
    the value through the instance, which the subclass intercepts, so the
    value is shown by its type there.
    """
    instance: object = hostile(decimal.Decimal, calls, 'Money')('1.50')
    calls.armed = True
    python_level: bool = isinstance(
        vars(decimal.Decimal)['__str__'], types.FunctionType
    )
    expected: str = "Decimal('1.50')"
    if python_level:
        expected = '<Money object>'
    assert shown(instance) == expected
    assert calls.names == []


def test_decimal_of_a_caller_context() -> None:
    """Write a plain Decimal without the letter case of the caller."""
    with decimal.localcontext() as context:
        context.capitals = 0
        assert shown(decimal.Decimal('1E+5')) in (
            "Decimal('1E+5')",
            "Decimal('1e+5')",
        )


def test_fraction_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Read a Fraction subclass through its slots (R1)."""
    instance: object = hostile(fractions.Fraction, calls)(-1, 3)
    calls.armed = True
    assert shown(instance) == 'Fraction(-1, 3)'
    assert calls.names == []


def test_fraction_without_its_slots() -> None:
    """Show a Fraction whose slots were never set by its type."""
    empty: object = object.__new__(
        type('Empty', (fractions.Fraction,), {'__slots__': ()})
    )
    assert shown(empty) == '<Empty object>'


@pytest.mark.parametrize(
    ('base', 'arguments', 'native'),
    [
        (datetime.date, (2000, 1, 2), 'Stamp(2000, 1, 2)'),
        (
            datetime.datetime,
            (2000, 1, 2, 3, 4, 5),
            'Stamp(2000, 1, 2, 3, 4, 5)',
        ),
        (datetime.time, (3, 4), 'Stamp(3, 4)'),
        (datetime.timedelta, (1,), 'Stamp(days=1)'),
    ],
)
def test_datetime_subclass_whose_hooks_raise(
    calls: Calls, base: type, arguments: tuple[int, ...], native: str
) -> None:
    """Read a datetime subclass only through native descriptors (R1).

    Where the fields are properties written in Python, as on PyPy, they
    read the instance, which the subclass intercepts, so the value is shown
    by its type there. The hook is never called on any interpreter.
    """
    instance: object = hostile(base, calls, 'Stamp')(*arguments)
    calls.armed = True
    native_fields: bool = isinstance(
        vars(datetime.date)['year'], types.GetSetDescriptorType
    )
    expected: str = native if native_fields else '<Stamp object>'
    assert shown(instance) == expected
    assert calls.names == []


@pytest.mark.parametrize('name', ['Day', 'date'])
def test_rebound_datetime_class_is_not_trusted(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Show a value of a class put in place of ``date`` by its type.

    With ``datetime.date`` rebound to a subclass whose ``year`` is a
    property that raises, the label took the subclass for the real class
    and read that property (PR85-R15-LABEL-CLASS-TRUST). A class counts
    only when no class after it in its order has its name, so the
    subclass is shown by its type, under its own name or under ``date``.
    """
    years: list[object] = []

    def year(self: object) -> int:
        years.append(self)
        raise RuntimeError('year of a rebound date')

    rebound: type = type(name, (datetime.date,), {'year': property(year)})
    monkeypatch.setattr(datetime, 'date', rebound)
    value: object = rebound(2000, 1, 2)
    assert shown(value) == f'<{name} object>'
    with pytest.raises(TypeError, match=f'<{name} object>'):
        exceptions.raise_exception(typing.cast(type[BaseException], value))
    assert years == []


def _unrelated_class(
    module: types.ModuleType,
    name: str,
    field: str,
    reads: list[str],
    bases: tuple[type, ...] = (),
) -> type:
    """Return a class named ``name`` that is not the one of ``module``.

    Its ``field`` and its ``__str__`` and ``__getinitargs__`` record the
    read and exit, as a hook of the caller could. For ``__repr__`` the
    ``__str__`` and ``__sizeof__`` are the native ones of ``object``, and
    the ``__str__`` calls the ``__repr__``. For ``inherited __repr__`` the
    class defines only the ``__repr__``, and the ``__str__`` of
    ``object`` is found through its order.
    """

    def exits(self: object, *args: object) -> str:
        reads.append(field)
        # Only the first read exits, so a report that shows the value
        # after a failure can still write it.
        if len(reads) > 1:
            return name
        raise SystemExit(f'{field} of an unrelated {name}')

    namespace: dict[str, object] = {
        '__module__': module.__name__,
        '__slots__': (),
        '__str__': exits,
        '__getinitargs__': exits,
    }
    # A ``time`` reads its ``hour`` before its ``second``.
    for each in ('hour', field) if field == 'second' else (field,):
        namespace[each] = property(exits)
    if field == '__repr__':
        namespace['__str__'] = object.__dict__['__str__']
        if '__sizeof__' in vars(object):
            namespace['__sizeof__'] = vars(object)['__sizeof__']
        namespace['__repr__'] = exits
    if field == 'inherited __repr__':
        del namespace['__str__']
        namespace['__repr__'] = exits
    return type(name, bases, namespace)


@pytest.mark.parametrize(
    ('module', 'name', 'field'),
    [
        (datetime, 'date', 'year'),
        (datetime, 'datetime', 'year'),
        (datetime, 'time', 'second'),
        (datetime, 'timedelta', 'days'),
        (decimal, 'Decimal', '_sign'),
        (decimal, 'Decimal', '__repr__'),
        (decimal, 'Decimal', 'inherited __repr__'),
    ],
)
def test_unrelated_class_under_a_standard_name_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
    module: types.ModuleType,
    name: str,
    field: str,
) -> None:
    """Show a value of an unrelated class put in place of a standard one.

    ``datetime.date`` rebound to a class of its own named ``date``, with a
    ``year`` property, passed the check by names, and the label read the
    property while ``raise_exception`` prepared its ``TypeError``, whose
    ``SystemExit`` replaced it (PR85-R20-LABEL-CLASS-IDENTITY). A field and
    a method are read now only when they are the native ones of the class
    or functions of the standard module, so the value is shown by its
    type.
    """
    reads: list[str] = []
    unrelated: type = _unrelated_class(module, name, field, reads)
    monkeypatch.setattr(module, name, unrelated)
    value: object = unrelated()
    assert shown(value) == f'<{name} object>'
    with pytest.raises(TypeError, match=f'<{name} object>'):
        exceptions.raise_exception(typing.cast(type[BaseException], value))
    assert reads == []


def test_class_with_a_colliding_key_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ask no namespace that holds a key of a ``str`` subclass.

    The lookup of ``__str__`` in it would run the ``__eq__`` of such a key
    with the hash of ``__str__`` (CVF-FINAL-01,
    PR85-R20-LABEL-CLASS-IDENTITY).
    """
    reads: list[str] = []
    calls: list[str] = []
    namespace: dict[str, object] = dict(
        vars(_unrelated_class(decimal, 'Decimal', '_sign', reads))
    )
    unrelated: type = colliding.make_class(
        'Decimal', (), namespace, '__str__', calls
    )
    monkeypatch.setattr(decimal, 'Decimal', unrelated)
    assert shown(unrelated()) == '<Decimal object>'
    assert reads == []
    if colliding.has_colliding_key(unrelated):
        assert calls == []


def _year(self: object) -> int:
    """Exit, as the getter of a year that the caller wrote."""
    raise SystemExit('a forged year ran')


@pytest.mark.parametrize('forgery', ['module globals', 'own slots'])
def test_datetime_class_made_at_run_time_is_not_read(
    monkeypatch: pytest.MonkeyPatch, forgery: str
) -> None:
    """Show a value of a ``date`` made at run time by its type.

    A getter made with ``types.FunctionType`` from the globals of
    ``datetime`` passes as a function of the module, and slots named
    ``year``, ``month`` and ``day`` are native descriptors of the class
    that holds them. Where the module written in C is loaded, its classes
    are static types, so a class made at run time in their place is not
    read at all. Without it, as on PyPy, the descriptors decide alone, and
    a getter built on the globals of the module runs
    (PR85-R20-LABEL-CLASS-IDENTITY).
    """
    namespace: dict[str, object] = {
        '__module__': 'datetime',
        '__slots__': ('year', 'month', 'day'),
    }
    if forgery == 'module globals':
        getter: types.FunctionType = types.FunctionType(
            _year.__code__, datetime.__dict__
        )
        namespace = {'__module__': 'datetime', '__slots__': ()}
        namespace['year'] = property(getter)
    unrelated: type = type('date', (), namespace)
    value: typing.Any = unrelated()
    if forgery == 'own slots':
        value.year, value.month, value.day = 2000, 1, 2
    monkeypatch.setattr(datetime, 'date', unrelated)
    if type(sys.modules.get('_datetime')) is types.ModuleType:
        assert shown(value) == '<date object>'
    elif forgery == 'own slots':
        assert shown(value) == 'datetime.date(2000, 1, 2)'
    else:
        with pytest.raises(SystemExit, match='a forged year ran'):
            shown(value)


def test_attribute_that_no_class_defines() -> None:
    """Refuse an attribute that no class in the order defines."""
    find: typing.Any = vars(_shown)['_standard_attribute']
    with pytest.raises(TypeError, match='the year of a int is unknown'):
        find(int, 'year', ())


def test_attribute_that_is_no_function_or_descriptor() -> None:
    """Refuse an attribute that is no function, property or native one."""
    standard: typing.Any = vars(_shown)['_standard']
    assert standard(staticmethod(len), int, ('builtins',)) is False


def test_unrelated_timezone_is_not_asked() -> None:
    """Show a ``tzinfo`` of an unrelated ``timezone`` class by its type.

    The arguments of a ``datetime.timezone`` are read through its
    ``__getinitargs__``, which an unrelated class of that name defines as
    it likes (PR85-R20-LABEL-CLASS-IDENTITY).
    """
    reads: list[str] = []
    unrelated: type = _unrelated_class(
        datetime, 'timezone', 'utc', reads, (datetime.tzinfo,)
    )
    zone: typing.Any = unrelated()
    value: datetime.time = datetime.time(1, 2, tzinfo=zone)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(datetime, 'timezone', unrelated)
        text: str = shown(value)
    assert text == 'datetime.time(1, 2, tzinfo=<timezone object>)'
    assert reads == []


@pytest.mark.parametrize('kind', ['no class', 'subclass name'])
def test_datetime_name_that_holds_no_trusted_class(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Show a real ``date`` by its type when its module name holds another.

    A name in the module that holds no class, or a class whose qualified
    name is a ``str`` subclass, is not taken for the class, so the label
    compares no name of a subclass (PR85-R15-LABEL-CLASS-TRUST).
    """
    real: type = datetime.date
    replacement: object = 5
    if kind == 'subclass name':
        replacement = type('date', (real,), {})
        type.__setattr__(
            replacement, '__qualname__', type('Name', (str,), {})('date')
        )
    monkeypatch.setattr(datetime, 'date', replacement)
    assert shown(real(2000, 1, 2)) == '<date object>'
    if kind == 'subclass name':
        assert shown(typing.cast(type, replacement)(2000, 1, 2)) == (
            '<date object>'
        )


def test_tzinfo_whose_methods_raise(calls: Calls) -> None:
    """Never ask an attached ``tzinfo`` for anything (R1)."""
    zone: object = hostile(datetime.tzinfo, calls, 'Zone')()
    stamp: datetime.datetime = datetime.datetime(
        2000, 1, 2, tzinfo=typing.cast(datetime.tzinfo, zone)
    )
    moment: datetime.time = datetime.time(
        3, 4, tzinfo=typing.cast(datetime.tzinfo, zone)
    )
    calls.armed = True
    assert shown(stamp) == (
        'datetime.datetime(2000, 1, 2, 0, 0, tzinfo=<Zone object>)'
    )
    assert shown(moment) == ('datetime.time(3, 4, tzinfo=<Zone object>)')
    assert calls.names == []


def test_timezone_with_subclassed_offset_and_name(calls: Calls) -> None:
    """Write a timezone from its offset and name, asking neither (R1)."""
    offset: datetime.timedelta = hostile(datetime.timedelta, calls, 'Offset')(
        hours=1
    )
    name: str = hostile(str, calls, 'Name')('Spam')
    zone: datetime.timezone = datetime.timezone(offset, name)
    calls.armed = True
    assert shown(datetime.datetime(2000, 1, 2, tzinfo=zone)) == (
        'datetime.datetime(2000, 1, 2, 0, 0, '
        "tzinfo=datetime.timezone(<Offset object>, 'Spam'))"
    )
    assert calls.names == []


def test_metaclass_whose_lookups_raise(calls: Calls) -> None:
    """Read the name of a class without its metaclass (R1)."""

    class Meta(type):
        """A metaclass whose attribute lookups record and raise."""

        def __getattribute__(cls, name: str) -> typing.Any:
            if calls.armed:
                calls.names.append(name)
                raise RuntimeError(name)
            return super().__getattribute__(name)

    special: type = Meta('Special', (), {'__module__': 'spam'})
    instance: object = special()
    calls.armed = True
    assert shown(instance) == '<Special object>'
    assert shown(special) == "<class 'spam.Special'>"
    assert _shown.type_name(instance) == 'Special'
    assert calls.names == []


def test_type_label_without_a_qualified_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to ``<object>`` when the type cannot be named."""

    class Broken:
        """A stand-in descriptor that raises."""

        def __get__(self, instance: object, owner: object = None) -> str:
            raise RuntimeError('no name')

    monkeypatch.setattr(_shown, '_TYPE_QUALNAME', Broken())
    monkeypatch.setattr(_shown, '_TYPE_NAME', Broken())
    assert _shown.type_label(5) == '<object>'
    assert _shown.type_name(5) == 'object'


def test_other_objects_by_their_type(calls: Calls) -> None:
    """Show any other object by its type, with no ``repr`` (R1)."""
    instance: object = hostile(object, calls, 'Thing')()
    calls.armed = True
    assert shown(instance) == '<Thing object>'
    assert calls.names == []


def test_containers_label_each_item(calls: Calls) -> None:
    """Show subclassed containers item by item, never by ``repr`` (R1)."""
    items: list[object] = [hostile(int, calls)(1), 'two']
    sequence: object = hostile(list, calls, 'Items')(items)
    pair: object = hostile(tuple, calls, 'Pair')(items)
    mapping: object = hostile(dict, calls, 'Mapping')({'key': items[0]})
    calls.armed = True
    assert shown(sequence) == "[1, 'two']"
    assert shown(pair) == "(1, 'two')"
    assert shown(mapping) == "{'key': 1}"
    assert calls.names == []


def test_cyclic_list() -> None:
    """Show a list that contains itself once."""
    cyclic: list[object] = []
    cyclic.append(cyclic)
    assert shown(cyclic) == '[[...]]'


def test_chain_of_shared_lists() -> None:
    """Visit a list that two items share only once.

    Each level refers twice to the level below, so a walk that does not
    stop at a shared list visits two to the power of the depth lists.
    """
    chain: list[object] = []
    for _ in range(200):
        chain = [chain, chain]
    assert shown(chain) == '[[[...], [...]], [...]]'


def test_shared_tuple_and_dict() -> None:
    """Mark a tuple and a dict that were shown once already."""
    pair: tuple[int, int] = (1, 2)
    mapping: dict[int, int] = {1: 2}
    assert shown([pair, pair, mapping, mapping]) == (
        '[(1, 2), (...), {1: 2}, {...}]'
    )


def test_depth_limit() -> None:
    """Open two levels of containers and no more."""
    assert shown([1, [2, [3, [4]]]]) == '[1, [2, [...]]]'


def test_item_limit() -> None:
    """Show eight items of a container and ``...`` for the rest."""
    assert shown(list(range(100))) == '[0, 1, 2, 3, 4, 5, 6, 7, ...]'
    assert shown(dict.fromkeys(range(100), 0)) == (
        '{0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0, ...}'
    )


def test_length_limit() -> None:
    """Cut the label so that it has at most 200 characters."""
    long_text: str = shown('a' * 1000)
    assert long_text == "'" + 'a' * 179 + '...'
    nested: str = shown(['b' * 150, 'c' * 150, 'd' * 150])
    assert nested == "['" + 'b' * 150 + "', '" + 'c' * 24 + '..., ...]'
    distinct: list[list[str]] = [[f'{row}' * 150] * 8 for row in range(8)]
    assert len(shown(distinct)) <= 200


def test_class_without_a_text_module() -> None:
    """Leave out a module that is not a string, as ``type.__repr__`` does."""
    odd: type = type('Odd', (), {'__module__': 5})
    assert shown(odd) == "<class 'Odd'>"


def test_module_that_is_not_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Import nothing for a module that is not loaded."""
    monkeypatch.setitem(sys.modules, 'decimal', None)
    monkeypatch.setitem(sys.modules, 'fractions', types.ModuleType('spam'))
    assert shown(object.__new__(Calls)) == '<Calls object>'
    # A class named like the one of the module that is not loaded.
    assert shown(type('Decimal', (), {})()) == '<Decimal object>'


@pytest.mark.parametrize(
    'value',
    [{'spam': 1}, ['spam'], ('spam',), {'spam'}, [{'spam': ('eggs',)}]],
    ids=['dict', 'list', 'tuple', 'set', 'nested'],
)
def test_shown_imports_nothing(
    monkeypatch: pytest.MonkeyPatch, value: object
) -> None:
    """Label a container without calling ``__import__`` (PR4-R9-11).

    On PyPy, subscripting ``dict`` at run time, as a ``typing.cast`` with
    ``dict[object, object]`` did, imports ``_pypy_generic_alias`` through
    ``builtins.__import__``, so an import hook of the caller ran while the
    message of an error was built.
    """
    import builtins

    calls: list[str] = []
    real: typing.Callable[..., object] = builtins.__import__

    def hook(name: str, *args: typing.Any, **kwargs: typing.Any) -> object:
        calls.append(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', hook)
    try:
        _shown.shown(value)
    finally:
        monkeypatch.undo()

    assert calls == []


def test_shown_class_names_of_a_str_subclass() -> None:
    """Copy the stored names of a class without its methods (PR4-R9-ERROR-04).

    On PyPy ``str.__str__`` of a ``str`` subclass calls its ``__len__``,
    so the label of a class whose ``__module__`` is such a string ran it.
    """
    calls: list[str] = []

    def length(self: str) -> int:
        calls.append('len')
        return str.__len__(self)

    def iterate(self: str) -> typing.Iterator[str]:
        calls.append('iter')
        return str.__iter__(self)

    hooked: type = type(
        'Hooked', (str,), {'__len__': length, '__iter__': iterate}
    )
    kind: type = type('Spam', (), {})
    type.__setattr__(kind, '__module__', hooked('eggs'))
    type.__setattr__(kind, '__qualname__', hooked('Ham.Spam'))
    assert _shown.shown(kind) == "<class 'eggs.Ham.Spam'>"
    assert _shown.shown(kind()) == '<Ham.Spam object>'
    assert calls == []


def _recorded_writers(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, int]]:
    """Wrap the scalar writers of ``_shown`` to record what they write.

    Returns:
        One ``(type name, length)`` per value a writer was handed.
    """
    written: list[tuple[str, int]] = []

    def recording(base: type, write: typing.Any) -> typing.Any:
        def run(value: typing.Any) -> str:
            sized: bool = base in (str, bytes, bytearray)
            size: int = len(value) if sized else 0
            written.append((base.__name__, size))
            text: str = write(value)
            return text

        return run

    scalars: tuple[tuple[type, typing.Any], ...] = vars(_shown)['_SCALARS']
    monkeypatch.setattr(
        _shown,
        '_SCALARS',
        tuple((base, recording(base, write)) for base, write in scalars),
    )
    return written


def test_budget_reads_no_more_than_it_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write no more of a value than the label shows (PR85-R9-LABEL-BUDGET).

    The key used up the budget, and the bytearray behind it was still
    written in full before its text was thrown away. A long key was
    written in full before it was cut as well.
    """
    written: list[tuple[str, int]] = _recorded_writers(monkeypatch)
    value: dict[str, bytearray] = {'x' * 1000: bytearray(10_000_000)}
    assert shown(value) == "{'" + 'x' * 178 + '...: ...}'
    assert written == [('str', 180)]


#: The repeated start and the end of each long text below.
TEXT_ENDS: list[tuple[str, str]] = [
    ('a', "'"),
    ('a', '"'),
    ('a', '\'"'),
    ("'", '"'),
    ('"', "'"),
    ("a'\\\n\x00\u20ac", ''),
]
BYTES_ENDS: list[tuple[bytes, bytes]] = [
    (b'a', b"'"),
    (b'a', b'"'),
    (b'a', b'\'"'),
    (b"'", b'"'),
    (b'"', b"'"),
    (b"a'\\\n\x00\xff", b''),
]
#: Long texts whose quotes differ between the shown start and the rest.
LONG_TEXTS: list[object] = [
    *(prefix * 300 + tail for prefix, tail in TEXT_ENDS),
    *(bytes(prefix * 300 + tail) for prefix, tail in BYTES_ENDS),
    *(bytearray(prefix * 300 + tail) for prefix, tail in BYTES_ENDS),
]


@pytest.mark.parametrize(
    'value', LONG_TEXTS, ids=lambda value: repr(value)[-12:]
)
@pytest.mark.parametrize('before', [0, 1, 150], ids=['alone', 'list', 'late'])
def test_cut_text_is_the_start_of_its_repr(value: object, before: int) -> None:
    """Show the start of the ``repr`` of a long text (PR85-R9-LABEL-BUDGET).

    Only the start of the value is written, and its quotes still follow
    from the whole value.
    """
    full: str = repr(value)
    if before == 0:
        assert shown(value) == full[:180] + '...'
    else:
        prefix: str = 'p' * (before - 1)
        label: str = shown([prefix, value]) if before > 1 else shown([value])
        start: str = f'[{prefix!r}, ' if before > 1 else '['
        left: int = 180 - len(start)
        assert label == start + full[:left] + '...]'


def test_cut_subclass_text_keeps_its_name(calls: Calls) -> None:
    """Name a long bytearray subclass as its ``repr`` does (R1).

    The text after the name is the ``repr`` of a plain ``bytearray`` of
    this interpreter: Python 3.15 stopped escaping a single quote inside
    double quotes there.
    """
    instance: object = hostile(bytearray, calls, 'Buffer')(b"'" * 500)
    text: object = hostile(str, calls)('"' * 500 + "'")
    plain: str = repr(bytearray(b"'" * 500))[len('bytearray') :]
    calls.armed = True
    assert shown(instance) == ('Buffer' + plain)[:180] + '...'
    assert shown(text) == ("'" + '"' * 500)[:180] + '...'
    assert calls.names == []


def test_int_beyond_the_default_digit_limit() -> None:
    """Describe a huge int by its size, limit or not (PR85-R9-LABEL-BUDGET).

    With the digit limit switched off, all its digits were written before
    the label cut them.
    """
    with int_digits.int_digit_limit(0):
        assert shown(10**4300) == '<int of 14285 bits>'
        assert shown(-(10**4300)) == '<int of 14285 bits>'
        assert shown(10**4300 - 1) == '9' * 180 + '...'

    # An interpreter without the setting has no limit, so the first int is
    # written as far as the label goes.
    with int_digits.int_digit_limit(640) as limited:
        first: str = shown(10**640)
        last: str = shown(10**640 - 1)
    assert first == (
        '<int of 2127 bits>' if limited else '1' + '0' * 179 + '...'
    )
    assert last == '9' * 180 + '...'


#: The length of the names and texts that no label may write in full.
HUGE: int = 10_000_000


def _recorded_takes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the length of every text that the labeller counts.

    Returns:
        One length per text handed to ``_Labeller.take``.
    """
    labeller: typing.Any = vars(_shown)['_Labeller']
    take: typing.Any = labeller.take
    lengths: list[int] = []

    def recording(self: object, text: str) -> str:
        lengths.append(len(text))
        result: str = take(self, text)
        return result

    monkeypatch.setattr(labeller, 'take', recording)
    return lengths


def named(base: type, name: str, **namespace: object) -> type:
    """Return a subclass of ``base`` named ``name``, qualified name too."""
    return type(name, (base,), dict(namespace))


def long_zone() -> datetime.timezone:
    """Return a timezone with a name of ``HUGE`` characters."""
    return datetime.timezone(datetime.timedelta(hours=1), 'z' * HUGE)


def long_class() -> type:
    """Return a class whose module and qualified name are ``HUGE`` long."""
    kind: type = named(object, 'K' * HUGE)
    kind.__module__ = 'm' * HUGE
    return kind


#: Values whose label held a fragment of ``HUGE`` characters, each built
#: from a fresh name, with the start of the label that is expected.
LONG_FRAGMENTS: dict[str, tuple[typing.Callable[[], object], str]] = {
    'datetime': (
        lambda: datetime.datetime(2000, 1, 2, tzinfo=long_zone()),
        'datetime.datetime(2000, 1, 2, 0, 0, tzinfo=datetime.timezone(',
    ),
    'time': (
        lambda: datetime.time(3, 4, tzinfo=long_zone()),
        'datetime.time(3, 4, tzinfo=datetime.timezone(',
    ),
    'tzinfo class': (
        lambda: datetime.time(
            3, 4, tzinfo=named(datetime.tzinfo, 'T' * HUGE)()
        ),
        'datetime.time(3, 4, tzinfo=<TTT',
    ),
    'datetime subclass': (
        lambda: named(datetime.date, 'D' * HUGE)(2000, 1, 2),
        '',
    ),
    'class': (long_class, "<class 'mmm"),
    'class name': (lambda: named(object, 'K' * HUGE), "<class '"),
    'object': (lambda: named(object, 'O' * HUGE)(), '<OOO'),
    'bytearray subclass': (
        lambda: named(bytearray, 'B' * HUGE)(b'spam'),
        'BBB',
    ),
}


@pytest.mark.parametrize(
    'kind', list(LONG_FRAGMENTS), ids=list(LONG_FRAGMENTS)
)
def test_long_fragments_are_cut_before_they_are_written(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Write no more of a name than the label shows (PR4-R9-ERROR-05).

    The budget of PR85-R9-LABEL-BUDGET reached the values of a dict and
    the plain texts only. A timezone named ``'z' * 10_000_000`` in a list,
    the name of a class, of its module, of a ``tzinfo`` class or of a
    ``datetime`` or ``bytearray`` subclass was written in full, and the
    label cut it after. Each now gets the characters that are left of the
    label, and the label starts as before.
    """
    make, start = LONG_FRAGMENTS[kind]
    value: object = make()
    lengths: list[int] = _recorded_takes(monkeypatch)
    label: str = shown([value])
    assert label.startswith('[' + start)
    assert label.endswith('...]')
    assert len(label) == 184
    assert max(lengths) < 1000


def test_type_name_of_a_long_class() -> None:
    """Cut the name of a class that ``type_name`` writes (PR4-R9-ERROR-05).

    ``import_.py`` and ``loguru.py`` put it into a message of their own.
    """
    instance: object = named(object, 'N' * HUGE)()
    assert _shown.type_name(instance) == 'N' * 200 + '...'
    assert _shown.type_label(instance) == '<' + 'N' * 200 + '... object>'
    assert _shown.type_name(5) == 'int'


def test_decimal_with_more_digits_than_a_label() -> None:
    """Show a Decimal that a label cannot hold by its type (PR4-R9-ERROR-05).

    Its text was written in full and then cut, a million characters for
    the 180 that the label shows. A Decimal is not written in part, so
    one whose digits may run past the label is shown by its type, read
    from its size without writing it. Shorter ones keep their text. The
    module written in Python, as on PyPy, converts the digits of a text
    through an int, under the digit limit of ``int``, so the million
    digits come from a tuple there.
    """
    digits: tuple[int, ...] = (1,) * 1_000_000
    huge: decimal.Decimal = decimal.Decimal((0, digits, 0))
    assert shown(huge) == '<Decimal object>'
    assert shown(decimal.Decimal('1' * 1000)) == '<Decimal object>'
    short: decimal.Decimal = decimal.Decimal('1' * 150)
    assert shown(short) == f"Decimal('{'1' * 150}')"
    assert shown(decimal.Decimal('1E+999999')) == "Decimal('1E+999999')"


def _raising_bool(calls: Calls) -> typing.Callable[[object], bool]:
    """Return a ``__bool__`` that records and raises once armed."""

    def run(self: object) -> bool:
        if calls.armed:
            calls.names.append('__bool__')
            raise RuntimeError('hook __bool__ was called')
        return int.__ne__(typing.cast(int, self), 0)

    return run


def test_fold_and_fields_are_not_truth_tested(calls: Calls) -> None:
    """Read the fold of a datetime without its hooks (PR4-R9-ERROR-05).

    The datetime module written in Python, as on PyPy, stores an int
    subclass as the fold unchanged, and its ``__bool__`` was called to
    decide whether ``fold=1`` is shown.
    """
    flag: type = hostile(int, calls, 'Flag', __bool__=_raising_bool(calls))
    stamp: datetime.datetime = datetime.datetime(
        2000, 1, 2, 3, 4, fold=flag(1)
    )
    moment: datetime.time = datetime.time(3, 4, fold=flag(1))
    calls.armed = True
    assert shown(stamp) == 'datetime.datetime(2000, 1, 2, 3, 4, fold=1)'
    assert shown(moment) == 'datetime.time(3, 4, fold=1)'
    assert calls.names == []


def test_datetime_number_that_is_no_int() -> None:
    """Refuse a field that is no int, as PyPy stores a fold of ``1.0``.

    The module written in Python checks the fold with ``in (0, 1)``, which
    ``1.0`` passes, and the label falls back to the type then.
    """
    # A function of the namespace of `datetime`, as the getter of the
    # module written in Python is.

    def one(self: object) -> float:
        return 1.0

    getter: types.FunctionType = types.FunctionType(
        one.__code__, datetime.__dict__
    )

    class Fields:
        """A stand-in for a ``datetime`` class with one field."""

        fold: property = property(getter)

    number: typing.Any = vars(_shown)['_datetime_number']
    with pytest.raises(TypeError, match='the fold of a datetime value'):
        number(Fields, Fields(), 'fold')


#: An int of eight million bits, a megabyte of digits in memory.
WIDE: int = 2**8_000_000


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (WIDE, '<int of 8000001 bits>'),
        (-WIDE, '<int of 8000001 bits>'),
        (fractions.Fraction(WIDE, 3), 'Fraction(<int of 8000001 bits>, 3)'),
        (fractions.Fraction(3, WIDE), 'Fraction(3, <int of 8000001 bits>)'),
        (10**4300 - 1, '9' * 180 + '...'),
    ],
    ids=['int', 'negative', 'numerator', 'denominator', 'widest shown'],
)
def test_int_is_sized_before_it_is_copied(
    monkeypatch: pytest.MonkeyPatch, value: object, expected: str
) -> None:
    """Copy no int that is too large to show (PR4-R9-ERROR-06).

    The int, or each part of a Fraction, was copied with ``int.__add__``
    before its size was known, a megabyte for a label of 21 characters.
    ``int.bit_length`` decides first, and only an int that the digit
    limit lets through, at most 14285 bits, is copied.
    """
    copies: list[int] = record_int_copies(monkeypatch, _shown)
    with int_digits.int_digit_limit(0):
        label: str = shown(value)
    assert label == expected
    assert [bits for bits in copies if bits > 14285] == []


class _RecordingExponent(int):
    """An exponent whose arithmetic and comparisons record their calls."""

    calls: typing.ClassVar[list[str]] = []

    def __add__(self, other: object) -> int:
        self.calls.append('__add__')
        return int.__add__(self, typing.cast(int, other))

    def __le__(self, other: object) -> bool:
        self.calls.append('__le__')
        return int.__le__(self, typing.cast(int, other))

    def __index__(self) -> int:
        self.calls.append('__index__')
        return int.__add__(self, 0)


class _RecordingText(str):
    """A text whose comparison and length record their calls."""

    calls: typing.ClassVar[list[str]] = []

    def __eq__(self, other: object) -> bool:
        self.calls.append('__eq__')
        return str.__eq__(self, typing.cast(str, other))

    def __ne__(self, other: object) -> bool:
        self.calls.append('__ne__')
        return str.__ne__(self, typing.cast(str, other))

    def __len__(self) -> int:
        self.calls.append('__len__')
        return str.__len__(self)

    __hash__ = str.__hash__


class _RecordingFlag:
    """A flag whose truth test records its calls."""

    calls: typing.ClassVar[list[str]] = []

    def __bool__(self) -> bool:
        self.calls.append('__bool__')
        return False


def _python_decimal(slots: dict[str, object]) -> object:
    """Return ``Decimal('1.5')`` of the module written in Python.

    Args:
        slots: Values to store in its slots after construction, by name.

    Returns:
        The value.
    """
    value: object = _pydecimal.Decimal('1.5')
    for name, slot_value in slots.items():
        _pydecimal.Decimal.__dict__[name].__set__(value, slot_value)
    return value


@pytest.mark.parametrize(
    'make',
    [
        pytest.param(
            lambda: _pydecimal.Decimal((_RecordingExponent(0), (1,), 0)),
            id='sign of a tuple',
        ),
        pytest.param(
            lambda: _pydecimal.Decimal((0, (1,), _RecordingExponent(0))),
            id='exponent of a tuple',
        ),
        pytest.param(
            # The stubs of `Decimal` take no text for the exponent of a
            # tuple, which the module itself takes for a special value.
            lambda: _pydecimal.Decimal(
                typing.cast(typing.Any, (0, (), _RecordingText('F')))
            ),
            id='special exponent of a tuple',
        ),
        pytest.param(
            lambda: _pydecimal.Decimal((0, (1,), 2**8000)),
            id='exponent longer than a label',
        ),
        pytest.param(
            lambda: _python_decimal({'_int': _RecordingText('15')}),
            id='digits',
        ),
        pytest.param(
            lambda: _python_decimal({'_is_special': _RecordingFlag()}),
            id='special flag',
        ),
        pytest.param(
            lambda: _python_decimal({'_int': '1' * 201}),
            id='digits longer than a label',
        ),
        pytest.param(lambda: _python_decimal({'_sign': 2}), id='sign of 2'),
        pytest.param(
            lambda: _python_decimal({'_is_special': True}),
            id='special with a number exponent',
        ),
        pytest.param(
            lambda: _python_decimal({'_exp': 'F'}),
            id='number with a special exponent',
        ),
        pytest.param(
            lambda: _python_decimal({'_is_special': True, '_exp': 'x'}),
            id='special with an unknown exponent',
        ),
    ],
)
def test_python_decimal_slots_are_checked_before_writing(
    monkeypatch: pytest.MonkeyPatch, make: typing.Callable[[], object]
) -> None:
    """Check every slot of a Python Decimal first (PR85-R10-DECIMAL-01).

    The module written in Python, as on PyPy, keeps the sign and the
    exponent of a tuple as they are given, so an int subclass there ran
    its ``__add__`` while ``Decimal.__str__`` wrote the label. Every slot
    that it reads must hold the exact type and range that the module
    stores itself, or the value is shown by its type.
    """
    monkeypatch.setitem(sys.modules, 'decimal', _pydecimal)
    value: object = make()
    calls: list[str] = []
    for recorder in (_RecordingExponent, _RecordingText, _RecordingFlag):
        monkeypatch.setattr(recorder, 'calls', calls)

    assert (shown(value), calls) == ('<Decimal object>', [])


@pytest.mark.parametrize(
    'text', ['1.50', '-0', '-sNaN', 'NaN123', '-Infinity', '1E+999999']
)
def test_python_decimal_keeps_its_label(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Show an ordinary Python Decimal by ``repr`` (PR85-R10-DECIMAL-01)."""
    monkeypatch.setitem(sys.modules, 'decimal', _pydecimal)
    value: object = _pydecimal.Decimal(text)
    assert shown(value) == repr(value)


@pytest.mark.parametrize(
    'parts',
    [(True, (1,), 0), (0, (1,), True), (False, (1,), False)],
    ids=['sign', 'exponent', 'both'],
)
def test_python_decimal_with_bool_parts_is_shown_by_its_type(
    monkeypatch: pytest.MonkeyPatch, parts: tuple[typing.Any, ...]
) -> None:
    """Show a Python Decimal with a bool part by its type (R13-A).

    The constructor keeps a ``bool`` sign or exponent of a tuple as given.
    PR85-R10-DECIMAL-01 wrote such a value, and the host ruling R13-A
    writes the fields only when they are of the exact builtin types, an
    ``int`` sign and exponent, so it is shown by its type now.
    """
    monkeypatch.setitem(sys.modules, 'decimal', _pydecimal)
    value: object = _pydecimal.Decimal(parts)
    assert shown(value) == '<Decimal object>'


#: Texts of Python Decimals that a label writes from the stored fields.
PYTHON_DECIMAL_TEXTS: list[str] = [
    '1.50',
    '-0',
    '0.000',
    '-0.0000012',
    '0.0000001',
    '123E+5',
    '-1.5E-999998',
    '1E+999999',
    '12345678901234567890.5',
    '-sNaN',
    'NaN123',
    'NaN',
    '-Infinity',
]


@pytest.mark.parametrize('text', PYTHON_DECIMAL_TEXTS)
def test_python_decimal_is_written_from_its_fields(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Write a Python Decimal without its methods (R13-A).

    ``Decimal.__str__`` written in Python reads the context and runs code
    of the module, so the label is written from the four stored fields
    instead, as ``repr`` writes it with the default context, and no
    method of ``Decimal`` and no ``Context`` is used.
    """
    monkeypatch.setitem(sys.modules, 'decimal', _pydecimal)
    value: object = _pydecimal.Decimal(text)
    expected: str = repr(value)

    def refuse(*args: object, **kwargs: object) -> typing.NoReturn:
        raise AssertionError('a method of Decimal ran')

    for name in ('__str__', '__repr__', '__format__'):
        monkeypatch.setattr(_pydecimal.Decimal, name, refuse)
    monkeypatch.setattr(_pydecimal, 'Context', refuse)
    assert shown(value) == expected


@pytest.mark.parametrize(
    'slots',
    [
        {'_exp': 1000000},
        {'_exp': -1000000},
        {'_sign': True},
        {'_exp': False},
    ],
    ids=['exponent of 7 digits up', 'down', 'bool sign', 'bool exponent'],
)
def test_python_decimal_outside_the_fields_rule(
    monkeypatch: pytest.MonkeyPatch, slots: dict[str, object]
) -> None:
    """Show a Python Decimal outside the rule by its type (R13-A).

    The fields are written only when the sign and the exponent are an
    exact ``int``, the digits a ``str`` within the label and the flag a
    ``bool``, and the exponent has at most 6 digits.
    """
    monkeypatch.setitem(sys.modules, 'decimal', _pydecimal)
    assert shown(_python_decimal(slots)) == '<Decimal object>'


def _second_fractions() -> types.ModuleType:
    """Return a second load of the ``fractions`` module."""
    spec: typing.Any = importlib.util.find_spec('fractions')
    module: types.ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    'case', ['second load', 'module not loaded', 'module replaced']
)
def test_fraction_is_recognised_by_its_slots(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Recognise a Fraction by the slots of its class (R13-B).

    A ``Fraction`` was recognised by identity with the class in
    ``sys.modules['fractions']``, so the class of a second load of the
    module, or any ``Fraction`` once that entry was gone or replaced, was
    shown by its type. The class that defines the slots, in a module
    named ``fractions``, decides now.
    """
    fraction_class: typing.Any = fractions.Fraction
    if case == 'second load':
        fraction_class = _second_fractions().Fraction
    elif case == 'module not loaded':
        monkeypatch.delitem(sys.modules, 'fractions')
    else:
        monkeypatch.setitem(sys.modules, 'fractions', types.ModuleType('spam'))
    assert shown(fraction_class(-1, 3)) == 'Fraction(-1, 3)'


@pytest.mark.parametrize(
    'namespace',
    [
        {'__slots__': ('_numerator', '_denominator'), '__module__': 'spam'},
        {'__module__': 'fractions', '_numerator': 1, '_denominator': 3},
    ],
    ids=['other module', 'no slots'],
)
def test_fraction_lookalike_is_shown_by_its_type(
    namespace: dict[str, object],
) -> None:
    """Show a lookalike of a Fraction by its type (R13-B).

    Slots of those names in another module, or a class of the module
    ``fractions`` whose names are no slots, are no ``Fraction``.
    """
    lookalike: type = type('Fraction', (), namespace)
    value: typing.Any = lookalike()
    if '__slots__' in namespace:
        value._numerator = 1
        value._denominator = 3
    assert shown(value) == '<Fraction object>'


@pytest.mark.parametrize(
    'target', ['__module__', '_numerator', '_denominator']
)
def test_fraction_class_with_a_colliding_key(target: str) -> None:
    """Tell a Fraction without comparing a key of its class (CVF-FINAL-01).

    The test of a Fraction looked ``__module__`` and the two slots up in
    the namespace of every class in the order of the value, and a lookup
    compares a stored key of the same hash with the name. A ``str``
    subclass key ran its ``__eq__`` there. Only a namespace of exact
    ``str`` keys is asked now, so such a class is no Fraction and gets the
    label of its type. PyPy stores the key as an exact ``str``, so there it
    is a Fraction.
    """
    calls: list[str] = []
    pretender: typing.Any = colliding.make_class(
        'Fraction',
        (),
        {
            '__slots__': ('_numerator', '_denominator'),
            '__module__': 'fractions',
        },
        target,
        calls,
    )
    value: typing.Any = object.__new__(pretender)
    value._numerator = 1
    value._denominator = 2
    # Setting the slots looks them up in the namespace of the class, which
    # compares the key too: no call of this package.
    calls.clear()
    expected: str = (
        '<Fraction object>'
        if colliding.has_colliding_key(pretender)
        else 'Fraction(1, 2)'
    )
    assert shown(value) == expected
    assert shown([value]) == f'[{expected}]'
    assert calls == []


def test_fraction_classes_are_checked_once() -> None:
    """Scan the namespace of a Fraction class once (CVF-FINAL-01).

    The check for keys of another type than ``str`` reads every key, so
    the verdict is kept for the class, which can only get exact ``str``
    keys after it was made.
    """
    recognised: dict[int, typing.Any] = vars(_shown)['_FRACTION_CLASSES']
    assert shown(fractions.Fraction(1, 3)) == 'Fraction(1, 3)'
    assert recognised[id(fractions.Fraction)]() is fractions.Fraction
    count: int = len(recognised)
    assert shown(fractions.Fraction(2, 3)) == 'Fraction(2, 3)'
    assert len(recognised) == count


def test_fraction_classes_are_not_kept_alive() -> None:
    """Let a recognised Fraction class go with its last reference.

    The verdict for a class was kept with the class itself, so every load
    of ``fractions`` that a label saw stayed alive with its module
    globals. The class is held weakly now, and the cache is emptied at
    16 classes (PR85-R21-FRACTION-CACHE-LIFETIME).
    """
    recognised: dict[int, typing.Any] = vars(_shown)['_FRACTION_CLASSES']
    loads: list[weakref.ref[type]]
    keys: set[int]
    with _without_machine_code():
        loads, keys = _show_fraction_loads(20, recognised)

    for _ in range(3):
        gc.collect()
    assert [load for load in loads if load() is not None] == []
    assert keys.isdisjoint(recognised)


def _show_fraction_loads(
    count: int, recognised: dict[int, typing.Any]
) -> tuple[list[weakref.ref[type]], set[int]]:
    """Show a Fraction of ``count`` loads of ``fractions``.

    Every class stays alive until the size of the cache is checked for
    all of them, so the limit of 16 is tested against live classes. Only
    weak references and ids leave this frame.

    Returns:
        A weak reference to each class and the set of their ids.
    """
    classes: list[type] = []
    for _ in range(count):
        classes.append(_second_fractions().Fraction)
        assert shown(classes[-1](1, 2)) == 'Fraction(1, 2)'
        assert len(recognised) <= 16
    return list(map(weakref.ref, classes)), set(map(id, classes))


@contextlib.contextmanager
def _without_machine_code() -> collections.abc.Generator[None, None, None]:
    """Run the block with the JIT of PyPy switched off.

    The machine code that the JIT of PyPy writes for a loop can hold a
    class it saw as a constant, which kept one of the loaded classes alive
    in about half the runs. PyPy has no call that reads the JIT settings
    back, so the defaults are restored afterwards. The test environments
    run with the defaults.
    """
    if sys.implementation.name != 'pypy':
        yield
        return
    jit: typing.Any = importlib.import_module('pypyjit')
    jit.set_param('off')
    jit.releaseall()
    try:
        yield
    finally:
        jit.set_param('default')


def test_module_namespace_with_a_colliding_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Find a class of ``datetime`` without comparing a key (CVF-FINAL-01).

    The label looked ``date`` up in the namespace of ``datetime``, and a
    key of a ``str`` subclass with the hash of ``date`` ran its ``__eq__``
    there. The namespace is read by iteration now, and only an exact
    ``str`` key is compared. The name ``date`` is taken out for the test,
    so the lookup reaches the key instead of stopping at the real entry,
    and the value is shown by its type.
    """
    calls: list[str] = []
    key: colliding.CollidingKey = colliding.colliding_key('date', calls)
    namespace: dict[str, object] = datetime.__dict__
    real: type = datetime.date
    monkeypatch.delitem(namespace, 'date')
    monkeypatch.setitem(namespace, key, None)
    key.armed = True
    try:
        assert shown(real(2000, 1, 2)) == '<date object>'
    finally:
        key.armed = False
    assert calls == []


def test_value_of_no_standard_class_reads_no_module() -> None:
    """Look no class of a standard module up for an unrelated value.

    Only a value with a class named like one of ``datetime`` or
    ``decimal`` has the namespace of that module scanned (CVF-FINAL-01).
    """
    assert not vars(_shown)['_named'](object, {'date', 'Decimal'})
    assert vars(_shown)['_named'](bool, {'int'})
