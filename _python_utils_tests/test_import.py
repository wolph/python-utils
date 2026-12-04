"""Tests for the import helpers in ``python_utils.import_``."""

import builtins
import collections.abc
import os
import pathlib
import re
import sys
import typing
import warnings
from types import ModuleType, SimpleNamespace

import pytest

from _python_utils_tests.int_copies import record_int_copies
from python_utils import formatters, import_, types

#: Top-level name of the package that the ``nested_module`` fixture creates.
NESTED_PACKAGE: str = 'python_utils_spam'


@pytest.fixture
def nested_module(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> collections.abc.Iterator[str]:
    """Create ``python_utils_spam.eggs.bacon`` and yield its dotted name."""
    package: pathlib.Path = tmp_path / NESTED_PACKAGE
    subpackage: pathlib.Path = package / 'eggs'
    subpackage.mkdir(parents=True)
    (package / '__init__.py').write_text('', encoding='utf-8')
    (subpackage / '__init__.py').write_text('', encoding='utf-8')
    (subpackage / 'bacon.py').write_text("ham = 'ham'\n", encoding='utf-8')
    (subpackage / 'needy.py').write_text(
        'import python_utils_missing_dependency\n', encoding='utf-8'
    )
    (subpackage / 'broken.py').write_text(
        "raise AttributeError('broken on purpose')\n", encoding='utf-8'
    )
    monkeypatch.setattr(sys, 'path', [str(tmp_path), *sys.path])

    yield f'{NESTED_PACKAGE}.eggs.bacon'

    imported: list[str] = [
        name for name in sys.modules if name.split('.')[0] == NESTED_PACKAGE
    ]
    for name in imported:
        del sys.modules[name]


def test_import_globals_relative_import() -> None:
    """Resolve relative imports across several levels."""
    for i in range(-1, 5):
        relative_import(i)


def relative_import(level: int) -> None:
    """Import ``.formatters`` relatively into a fake module dict."""
    locals_: types.Dict[str, types.Any] = {}
    globals_ = {'__name__': 'python_utils.import_'}
    import_.import_global('.formatters', locals_=locals_, globals_=globals_)
    assert 'camel_to_underscore' in globals_


def test_import_globals_without_inspection() -> None:
    """Import a module without inspecting the caller frame."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    import_.import_global(
        'python_utils.formatters', locals_=locals_, globals_=globals_
    )
    assert 'camel_to_underscore' in globals_


def test_import_globals_single_method() -> None:
    """Import only the single named attribute."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    import_.import_global(
        'python_utils.formatters',
        ['camel_to_underscore'],
        locals_=locals_,
        globals_=globals_,
    )
    assert 'camel_to_underscore' in globals_


def test_import_globals_with_inspection() -> None:
    """Infer the target globals from the caller frame."""
    import_.import_global('python_utils.formatters')
    assert 'camel_to_underscore' in globals()


def test_import_globals_missing_module() -> None:
    """Ignore ``ImportError`` for a missing module (locals_)."""
    import_.import_global(
        'python_utils.spam', exceptions=ImportError, locals_=locals()
    )
    assert 'camel_to_underscore' in globals()


def test_import_locals_missing_module() -> None:
    """Ignore ``ImportError`` for a missing module (globals_)."""
    import_.import_global(
        'python_utils.spam', exceptions=ImportError, globals_=globals()
    )
    assert 'camel_to_underscore' in globals()


def test_import_global_nested_module(nested_module: str) -> None:
    """Import a dotted name whose last module nothing imported before."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    assert nested_module not in sys.modules
    import_.import_global(nested_module, locals_=locals_, globals_=globals_)
    assert globals_['ham'] == 'ham'


def test_import_global_missing_nested_module(nested_module: str) -> None:
    """Keep the ``ImportError`` for a nested module that does not exist."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    error: types.Any = import_.import_global(
        f'{nested_module}.sausage',
        exceptions=ImportError,
        locals_=locals_,
        globals_=globals_,
    )
    assert type(error) is ImportError
    assert str(error) == f'No module named {nested_module}.sausage'


def test_import_global_attribute_of_non_module() -> None:
    """Report a path through an object that is not a module as missing."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    error: types.Any = import_.import_global(
        'os.environ.spam',
        exceptions=ImportError,
        locals_=locals_,
        globals_=globals_,
    )
    assert type(error) is ImportError
    assert str(error) == 'No module named os.environ.spam'


def test_import_global_nested_module_missing_dependency(
    nested_module: str,
) -> None:
    """Show the missing dependency of a nested module that does exist."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(ModuleNotFoundError) as raised:
        import_.import_global(
            f'{NESTED_PACKAGE}.eggs.needy', locals_=locals_, globals_=globals_
        )

    assert raised.value.name == 'python_utils_missing_dependency'


def test_import_global_nested_module_import_error(nested_module: str) -> None:
    """Show the error that a nested module raises while it is imported."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(AttributeError, match='broken on purpose'):
        import_.import_global(
            f'{NESTED_PACKAGE}.eggs.broken', locals_=locals_, globals_=globals_
        )


def test_import_global_looks_an_attribute_up_once(
    nested_module: str, tmp_path: pathlib.Path
) -> None:
    """Ask a module for an attribute once, also when it computes it.

    The computed attribute is a module. Up to 4.2.2 this test let it be a
    list, which is a target that is not a module and raises since S17.
    """
    lazy: pathlib.Path = tmp_path / NESTED_PACKAGE / 'eggs' / 'lazy.py'
    lazy.write_text(
        'import types\n\n'
        'calls = []\n\n\n'
        'def __getattr__(name):\n'
        "    if name == 'computed':\n"
        '        calls.append(name)\n'
        "        return types.ModuleType('computed')\n"
        '    raise AttributeError(name)\n',
        encoding='utf-8',
    )
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    import_.import_global(
        f'{NESTED_PACKAGE}.eggs.lazy.computed',
        locals_=locals_,
        globals_=globals_,
    )

    assert sys.modules[f'{NESTED_PACKAGE}.eggs.lazy'].calls == ['computed']


def test_import_global_computed_attribute_that_is_not_a_module(
    nested_module: str, tmp_path: pathlib.Path
) -> None:
    """Raise ``ImportError`` for a computed attribute that is no module (S17).

    A module's ``__getattr__`` serves a list here. 4.2.2 copied the public
    methods of that list into the scope.
    """
    lazy: pathlib.Path = tmp_path / NESTED_PACKAGE / 'eggs' / 'lazy.py'
    lazy.write_text(
        'calls = []\n\n\n'
        'def __getattr__(name):\n'
        "    if name == 'computed':\n"
        '        calls.append(name)\n'
        '        return calls\n'
        '    raise AttributeError(name)\n',
        encoding='utf-8',
    )
    name: str = f'{NESTED_PACKAGE}.eggs.lazy.computed'
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(ImportError, match=f'{name} is not a module'):
        import_.import_global(name, locals_={}, globals_=globals_)

    assert globals_ == {'__name__': __name__}
    assert sys.modules[f'{NESTED_PACKAGE}.eggs.lazy'].calls == ['computed']

    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_={}, globals_=globals_
    )
    assert type(error) is ImportError
    assert globals_ == {'__name__': __name__}


def test_import_global_missing_below_detached_module(
    nested_module: str, tmp_path: pathlib.Path
) -> None:
    """Name the requested module when a module has another name itself."""
    detached: pathlib.Path = tmp_path / NESTED_PACKAGE / 'eggs' / 'detached.py'
    detached.write_text(
        "import types\n\nspam = types.ModuleType('python_utils_detached')\n",
        encoding='utf-8',
    )
    name: str = f'{NESTED_PACKAGE}.eggs.detached.spam.sausage'
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_=locals_, globals_=globals_
    )

    assert type(error) is ImportError
    assert str(error) == f'No module named {name}'


class FormatBomb(str):
    """A ``str`` whose own formatting and conversion raise."""

    def __format__(self, spec: str) -> str:
        """Refuse to be formatted."""
        raise RuntimeError('formatted')

    def __str__(self) -> str:
        """Refuse to be converted."""
        raise RuntimeError('converted')


@pytest.mark.parametrize(
    'detached_name', [FormatBomb('python_utils_detached'), 5, None], ids=repr
)
def test_import_global_missing_below_a_module_with_an_odd_name(
    monkeypatch: pytest.MonkeyPatch, detached_name: object
) -> None:
    """Raise ``ImportError`` without formatting the name of a module.

    A detached module whose ``__name__`` is a ``str`` subclass with a
    ``__format__`` that raises made the missing submodule below it raise
    that ``RuntimeError``, as in 4.2.2. Its stored text is used now, and a
    name that is no string names no module (PR85-R13-IMPORT-PARENT-FORMAT).
    """
    package: ModuleType = ModuleType('python_utils_odd_parent')
    detached: ModuleType = ModuleType('python_utils_detached')
    detached.__name__ = typing.cast(str, detached_name)
    package.__dict__['alias'] = detached
    monkeypatch.setitem(sys.modules, 'python_utils_odd_parent', package)
    name: str = 'python_utils_odd_parent.alias.missing'
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_={}, globals_=globals_
    )

    assert type(error) is ImportError
    assert ImportError.__dict__['msg'].__get__(error) == (
        f'No module named {name}'
    )
    assert globals_ == {'__name__': __name__}


@pytest.mark.parametrize(
    'names', [None, ['virtual', 'none', '_private', 'missing']]
)
def test_import_global_lazy_module_exports(
    monkeypatch: pytest.MonkeyPatch, names: list[str] | None
) -> None:
    """Read declared and explicit exports through module __getattr__."""
    module_name = 'python_utils_lazy_export_fixture'
    module = ModuleType(module_name)
    calls: dict[str, int] = {}

    def lookup(name: str) -> types.Any:
        """Provide public names that are deliberately absent from dir()."""
        calls[name] = calls.get(name, 0) + 1
        if name == 'virtual':
            return 42
        if name == 'none':
            return None
        raise AttributeError(name)

    module.__dict__['__getattr__'] = lookup
    module.__dict__['__all__'] = ['virtual', 'none', '_private', 'missing']
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    import_.import_global(module_name, names, locals_={}, globals_=scope)
    assert scope == {'virtual': 42, 'none': None}
    assert calls['virtual'] == calls['none'] == 1


@pytest.mark.parametrize('error', [ImportError, RuntimeError])
def test_import_global_skips_failing_lazy_exports(
    monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    """Skip a lazy export that fails to resolve, as 4.x did."""
    module_name = 'python_utils_failing_lazy_fixture'
    module = ModuleType(module_name)

    def lookup(name: str) -> types.Any:
        """Serve one working and one failing lazy export."""
        if name == 'working':
            return 1
        if name == 'broken':
            raise error('optional dependency missing')
        raise AttributeError(name)

    module.__dict__['__getattr__'] = lookup
    module.__dict__['__all__'] = ['eager', 'working', 'broken']
    module.__dict__['eager'] = 0
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    result = import_.import_global(module_name, locals_={}, globals_=scope)
    assert result is None
    assert scope == {'eager': 0, 'working': 1}


class ListingModule(ModuleType):
    """A module whose ``dir()`` lists names that its lookup does not have."""

    def __dir__(self) -> list[str]:
        """List a name that the module cannot give."""
        return ['eggs', 'optional']

    def __getattr__(self, name: str) -> types.Any:
        """Have no attribute but those of the namespace."""
        raise AttributeError(name)


@pytest.mark.parametrize('names', [None, ['optional', 'eggs']])
def test_import_global_skips_a_listed_name_without_attribute(
    monkeypatch: pytest.MonkeyPatch, names: list[str] | None
) -> None:
    """Skip a name that ``dir()`` lists but the module lacks (PR4-R8-04).

    The lookup of a name that ``dir()`` lists was not guarded, so its
    ``AttributeError`` escaped ``import_global``, where a requested name
    that the module does not export is skipped. Other errors of such a
    lookup are still passed on.
    """
    module_name = 'python_utils_listing_fixture'
    module = ListingModule(module_name)
    module.__dict__['eggs'] = 1
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    result = import_.import_global(
        module_name, names, locals_={}, globals_=scope
    )
    assert result is None
    assert scope == {'eggs': 1}


def test_import_global_ignores_names_that_are_not_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip entries of ``modules`` and ``__all__`` that are not names."""
    module_name = 'python_utils_odd_all_fixture'
    module = ModuleType(module_name)
    module.__dict__['__all__'] = ['eggs', 1]
    module.__dict__['eggs'] = 1
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    import_.import_global(module_name, locals_={}, globals_=scope)
    assert scope == {'eggs': 1}

    names: types.Any = ['sep', 1, b'sep']
    scope = {}
    import_.import_global('os', names, locals_={}, globals_=scope)
    assert list(scope) == ['sep']


def test_import_global_requested_name_needs_an_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Leave a catch-all ``__getattr__`` alone for undeclared names."""
    module_name = 'python_utils_catch_all_fixture'
    module = ModuleType(module_name)
    calls: list[str] = []

    def lookup(name: str) -> str:
        """Answer every name, as a lazy submodule loader would."""
        calls.append(name)
        return f'auto-{name}'

    module.__dict__['__getattr__'] = lookup
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    import_.import_global(module_name, ['eggs'], locals_={}, globals_=scope)
    assert scope == {}
    assert 'eggs' not in calls


@pytest.fixture
def deep_package(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> collections.abc.Iterator[str]:
    """Create ``testrel.nested.deeper`` with importable helper modules."""
    package: pathlib.Path = tmp_path / 'testrel'
    nested: pathlib.Path = package / 'nested'
    deeper: pathlib.Path = nested / 'deeper'
    deeper.mkdir(parents=True)
    (package / '__init__.py').write_text('', encoding='utf-8')
    (nested / '__init__.py').write_text('', encoding='utf-8')
    (deeper / '__init__.py').write_text('', encoding='utf-8')
    (package / 'helper.py').write_text('value = 42\n', encoding='utf-8')
    (nested / 'inner.py').write_text(
        "inner_value = 'inner'\n", encoding='utf-8'
    )
    monkeypatch.setattr(sys, 'path', [str(tmp_path), *sys.path])

    yield 'testrel'

    imported: list[str] = [
        name for name in sys.modules if name.split('.')[0] == 'testrel'
    ]
    for name in imported:
        del sys.modules[name]


def test_import_globals_relative_import_two_dots(deep_package: str) -> None:
    """Resolve ``..helper`` two levels up, to ``testrel.helper`` (#73)."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__package__': 'testrel.nested'}
    import_.import_global('..helper', locals_=locals_, globals_=globals_)
    assert globals_['value'] == 42


def test_import_globals_relative_import_three_dots(deep_package: str) -> None:
    """Resolve ``...helper`` three levels up, to ``testrel.helper`` (#73)."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {
        '__package__': 'testrel.nested.deeper'
    }
    import_.import_global('...helper', locals_=locals_, globals_=globals_)
    assert globals_['value'] == 42


def test_import_globals_relative_import_one_dot(deep_package: str) -> None:
    """Keep resolving a single leading dot one level up (#73 control)."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__package__': 'testrel.nested'}
    import_.import_global('.inner', locals_=locals_, globals_=globals_)
    assert globals_['inner_value'] == 'inner'


def test_import_globals_relative_import_dots_only(deep_package: str) -> None:
    """Reject a dots-only name, which names no module to import (#73)."""
    locals_: types.Dict[str, types.Any] = {}
    globals_: types.Dict[str, types.Any] = {'__package__': 'testrel.nested'}
    with pytest.raises(ImportError):
        import_.import_global('..', locals_=locals_, globals_=globals_)


def test_import_globals_relative_import_dots_only_exception(
    deep_package: str,
) -> None:
    """Keep raising ModuleNotFoundError for a dots-only name, as 4.2.0 did."""
    globals_: types.Dict[str, types.Any] = {
        '__package__': 'testrel.nested.deeper'
    }
    error = import_.import_global(
        '...',
        exceptions=ModuleNotFoundError,
        locals_={},
        globals_=globals_,
    )
    assert isinstance(error, ModuleNotFoundError)


def test_import_globals_relative_import_beyond_top_level(
    deep_package: str,
) -> None:
    """Raise ModuleNotFoundError above the top-level package, as 4.2.0 did."""
    globals_: types.Dict[str, types.Any] = {
        '__package__': 'testrel.nested.deeper'
    }
    with pytest.raises(ModuleNotFoundError, match='beyond top-level'):
        import_.import_global('....helper', locals_={}, globals_=globals_)


def test_import_globals_empty_name() -> None:
    """Keep raising IndexError for an empty name, as 4.2.0 did."""
    with pytest.raises(IndexError):
        import_.import_global('', locals_={}, globals_={'__package__': ''})


def test_import_globals_relative_import_trailing_dot(
    deep_package: str,
) -> None:
    """Raise ModuleNotFoundError for ``..helper.``, as 4.2.0 did."""
    globals_: types.Dict[str, types.Any] = {'__package__': 'testrel.nested'}
    with pytest.raises(ModuleNotFoundError):
        import_.import_global('..helper.', locals_={}, globals_=globals_)


def test_import_global_relative_name_without_parent() -> None:
    """Raise ``ImportError`` for a relative name in a scope without a parent.

    Python raises ``KeyError`` when the globals name no package, spec or
    module at all, which ``exceptions=ImportError`` does not catch.
    """
    error: types.Any = import_.import_global('.x', None, ImportError, {}, {})
    assert type(error) is ImportError
    assert 'no known parent package' in str(error)

    with pytest.raises(ImportError, match='no known parent package'):
        import_.import_global('.x', locals_={}, globals_={})

    with pytest.raises(ModuleNotFoundError, match='no known parent package'):
        import_.import_global('..x', locals_={}, globals_={})

    empty: types.Dict[str, types.Any] = {'__package__': None, '__spec__': None}
    with pytest.raises(ImportError, match='no known parent package'):
        import_.import_global('.x', locals_={}, globals_=empty)


@pytest.mark.parametrize('name', [None, 5, b'os', ['os']])
def test_import_global_name_must_be_a_string(name: object) -> None:
    """Raise ``TypeError`` for a name that is not a string."""
    import_global: types.Any = import_.import_global
    with pytest.raises(TypeError, match='name must be a str'):
        import_global(name, locals_={}, globals_={'__name__': __name__})


@pytest.mark.parametrize('level', [2**31, sys.maxsize, 10**30])
def test_import_global_level_beyond_c_int(level: int) -> None:
    """Raise ``ValueError`` for a level that no import can use.

    Python raises ``OverflowError`` for it, or ``KeyError`` on PyPy.
    """
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(ValueError, match='level must be at most'):
        import_.import_global(
            'os', ['sep'], locals_={}, globals_=globals_, level=level
        )

    error: types.Any = import_.import_global(
        'os', ['sep'], ValueError, {}, globals_, level
    )
    assert type(error) is ValueError
    assert 'sep' not in globals_


@pytest.mark.parametrize('name', ['.formatters', '..formatters'])
@pytest.mark.parametrize('level', [2**31, sys.maxsize, 10**30])
def test_import_global_level_beyond_c_int_with_a_relative_name(
    name: str, level: int
) -> None:
    """Check the level that was passed, also for a relative name (R4-06).

    The leading dots of a relative name replace the level. The check ran
    after that, so the name was imported with a level that the same call
    with an absolute name rejects.
    """
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ValueError, match='level must be at most'):
        import_.import_global(
            name,
            ['camel_to_underscore'],
            locals_={},
            globals_=globals_,
            level=level,
        )

    error: types.Any = import_.import_global(
        name, ['camel_to_underscore'], ValueError, {}, globals_, level
    )
    assert type(error) is ValueError
    assert globals_ == {'__package__': 'python_utils'}


#: An int with more digits than CPython writes as a decimal by default.
HUGE: int = 10**5000


class Unshowable:
    """A value whose ``repr`` raises."""

    def __repr__(self) -> str:
        """Fail as a ``__repr__`` of its own can."""
        raise RuntimeError('no repr')


@pytest.mark.parametrize('name', ['os', '.formatters'])
def test_import_global_level_beyond_the_digit_limit(name: str) -> None:
    """Name the level and its limit for a level of 5,001 digits (PR4-R7-05).

    The message wrote the level as a decimal, which CPython refuses for an
    int of more than 4,300 digits by default. Its ``ValueError`` replaced
    the one about the level, without the level or the limit in it.
    """
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ValueError, match='level must be at most') as caught:
        import_.import_global(name, locals_={}, globals_=globals_, level=HUGE)

    assert str(caught.value) == (
        f'level must be at most {2**31 - 1}, got <int of 16610 bits>'
    )
    error: types.Any = import_.import_global(
        name, ['sep'], ValueError, {}, globals_, HUGE
    )
    assert str(error) == str(caught.value)
    assert globals_ == {'__package__': 'python_utils'}


@pytest.mark.parametrize(
    ('value', 'shown'),
    [
        ([HUGE], '[<int of 16610 bits>]'),
        (Unshowable(), '<Unshowable object>'),
    ],
    ids=['digits', 'repr'],
)
def test_import_global_argument_that_cannot_be_shown(
    value: object, shown: str
) -> None:
    """Raise the ``TypeError`` for a name or level without a text (PR4-R7-05).

    The messages hold the ``repr`` of the value. A list with an int of
    5,001 digits raised the ``ValueError`` of the digit limit instead, and
    a ``__repr__`` that raises raised its own error. The items of a list
    are shown one by one now, and no ``repr`` of the caller is called
    (R9-ERROR-01).
    """
    import_global: types.Any = import_.import_global
    with pytest.raises(TypeError) as caught:
        import_global(value, locals_={}, globals_={})

    type_name: str = type(value).__name__
    assert str(caught.value) == f'name must be a str, got {type_name}: {shown}'
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(TypeError) as caught:
        import_global('os', locals_={}, globals_=globals_, level=value)

    assert str(caught.value) == (
        f'level must be an int, got {type_name}: {shown}'
    )
    assert globals_ == {'__name__': __name__}


def test_import_global_relative_name_replaces_a_level_that_fits() -> None:
    """Keep ignoring a level that fits when the name has leading dots.

    The dots replace the level, so one of another type is never used.
    """
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    import_global: types.Any = import_.import_global
    levels: tuple[object, ...] = (-1, 0, 1, 5, 2**31 - 1, None, 1e30, 2.0, '1')
    for level in levels:
        import_global(
            '.formatters',
            ['camel_to_underscore'],
            locals_={},
            globals_=globals_,
            level=level,
        )
        imported = globals_.pop('camel_to_underscore')
        assert imported


#: Levels of the wrong type, of every magnitude.
NOT_A_LEVEL: tuple[object, ...] = (
    1.5,
    2.0,
    0.0,
    -1.5,
    1e30,
    float('inf'),
    float('nan'),
    None,
    '1',
    (1,),
)


@pytest.mark.parametrize('level', NOT_A_LEVEL, ids=repr)
@pytest.mark.parametrize(
    'scope',
    [{}, {'__name__': __name__}, {'__package__': 'python_utils'}],
    ids=['no scope', 'module', 'package'],
)
def test_import_global_level_that_is_not_an_int(
    level: object, scope: types.Dict[str, types.Any]
) -> None:
    """Raise ``TypeError`` for a level of the wrong type (PR4-07).

    The type comes first, whatever the number is and whatever scope the
    call has. The checks of the value used to answer before it: ``1.5`` in
    a scope without a package raised ``ImportError``, ``1e30`` raised
    ``ValueError``, and ``-1.5`` imported the name.
    """
    import_global: types.Any = import_.import_global
    globals_: types.Dict[str, types.Any] = dict(scope)
    with pytest.raises(TypeError, match='level must be an int, got '):
        import_global(
            'os', ['sep'], locals_={}, globals_=globals_, level=level
        )

    error: types.Any = import_global(
        'os', ['sep'], TypeError, {}, globals_, level
    )
    assert type(error) is TypeError
    assert repr(level) in str(error)
    assert globals_ == scope


@pytest.mark.parametrize('level', [True, False, -1, -(10**30)], ids=repr)
def test_import_global_level_that_is_an_int(level: int) -> None:
    """Keep taking every ``int`` that an import can use, ``bool`` included.

    ``True`` is one level up, which has no package to start from here.
    Zero and anything below it is an absolute import.
    """
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    import_.import_global(
        'os' if level <= 0 else 'formatters',
        ['sep', 'camel_to_underscore'],
        locals_={},
        globals_=globals_,
        level=level,
    )
    assert len(globals_) == 2


class _ComparingLevel(int):
    """An ``int`` level whose comparisons and conversions are recorded.

    Every comparison answers as the opposite of the stored number would,
    so a check that asks the level itself goes the wrong way.
    """

    calls: typing.ClassVar[list[str]] = []

    def __gt__(self, other: int) -> bool:
        _ComparingLevel.calls.append('gt')
        return not int.__gt__(self, other)

    def __ge__(self, other: int) -> bool:
        _ComparingLevel.calls.append('ge')
        return not int.__ge__(self, other)

    def __lt__(self, other: int) -> bool:
        _ComparingLevel.calls.append('lt')
        return not int.__lt__(self, other)

    def __le__(self, other: int) -> bool:
        _ComparingLevel.calls.append('le')
        return not int.__le__(self, other)

    def __int__(self) -> int:
        _ComparingLevel.calls.append('int')
        return 0

    def __index__(self) -> int:
        _ComparingLevel.calls.append('index')
        return 0

    __hash__ = int.__hash__


@pytest.mark.parametrize(
    ('level', 'name', 'expected'),
    [
        (0, 'os', ['sep']),
        (-1, 'os', ['sep']),
        (1, 'formatters', ['camel_to_underscore']),
    ],
)
def test_import_global_reads_an_int_subclass_level_once(
    level: int, name: str, expected: list[str]
) -> None:
    """Import with the number an ``int`` subclass stores (PR4-R9-2).

    The level is copied to a plain ``int`` once it is known to be an
    ``int``, and the checks and the import use the copy, so no comparison
    or conversion of the subclass runs.
    """
    _ComparingLevel.calls.clear()
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    import_.import_global(
        name,
        ['sep', 'camel_to_underscore'],
        locals_={},
        globals_=globals_,
        level=_ComparingLevel(level),
    )
    assert sorted(k for k in globals_ if k != '__package__') == expected
    assert _ComparingLevel.calls == []


def test_import_global_rejects_a_large_int_subclass_level() -> None:
    """Check the limit on the stored number of an ``int`` subclass (PR4-R9-2).

    The subclass answers ``>`` with ``False`` for a level above the
    limit, which must not let it through to ``__import__``.
    """
    _ComparingLevel.calls.clear()
    with pytest.raises(ValueError, match='level must be at most 2147483647'):
        import_.import_global(
            'os',
            ['sep'],
            locals_={},
            globals_={'__package__': 'python_utils'},
            level=_ComparingLevel(2**40),
        )
    assert _ComparingLevel.calls == []


class _HookedName(str):
    """A ``str`` whose methods lie about its text and are recorded.

    The hash is that of the text, so a set or dict built by the caller
    finds it, and building one is not counted.
    """

    calls: typing.ClassVar[list[str]] = []

    def split(self, *args: typing.Any, **kwargs: typing.Any) -> list[str]:
        _HookedName.calls.append('split')
        return ['nope']

    def lstrip(self, *args: typing.Any, **kwargs: typing.Any) -> str:
        _HookedName.calls.append('lstrip')
        return 'nope'

    def rsplit(self, *args: typing.Any, **kwargs: typing.Any) -> list[str]:
        _HookedName.calls.append('rsplit')
        return ['nope']

    def rpartition(self, *args: typing.Any) -> tuple[str, str, str]:
        _HookedName.calls.append('rpartition')
        return ('nope', '.', 'nope')

    def __len__(self) -> int:
        _HookedName.calls.append('len')
        return 0

    def __getitem__(self, *args: typing.Any) -> str:
        _HookedName.calls.append('getitem')
        return '_'

    def __eq__(self, other: object) -> bool:
        _HookedName.calls.append('eq')
        return False

    def __str__(self) -> str:
        _HookedName.calls.append('str')
        return 'nope'

    __hash__ = str.__hash__


#: A class whose objects claim ``str`` as their ``__class__``.
_ClaimsStr: type = type(
    '_ClaimsStr', (), {'__class__': str, '__hash__': object.__hash__}
)


def test_import_global_reads_the_text_of_a_str_subclass() -> None:
    """Import by the text a ``str`` subclass stores (PR4-R9-5).

    The name, the requested names and the package of the scope are copied
    to plain strings once they are known to be strings, so a method of
    the subclass neither decides what is imported nor runs.
    """
    _HookedName.calls.clear()
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    import_.import_global(
        _HookedName('os.path'),
        [_HookedName('sep'), _HookedName('curdir')],
        locals_={},
        globals_=globals_,
    )
    assert globals_ == {
        '__name__': __name__,
        'sep': os.sep,
        'curdir': os.curdir,
    }
    assert [type(key) for key in globals_] == [str, str, str]

    scope: types.Dict[str, types.Any] = {
        '__name__': 'python_utils.spam',
        '__package__': _HookedName('python_utils'),
    }
    import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore

    spec: types.Any = ModuleType('spec')
    spec.parent = _HookedName('python_utils')
    scope = {'__name__': 'python_utils.spam', '__spec__': spec}
    import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore

    scope = {'__name__': _HookedName('python_utils.spam')}
    with pytest.warns(ImportWarning):
        import_.import_global(
            '.formatters',
            ['camel_to_underscore'],
            locals_={},
            globals_=scope,
        )
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore
    assert _HookedName.calls == []


def test_import_global_skips_a_name_that_claims_to_be_a_str() -> None:
    """Skip a requested name that is no ``str`` by its type (PR4-R9-5).

    4.2.2 asked ``isinstance``, which believes ``__class__``, and passed
    the object to ``getattr``, which raised ``TypeError``.
    """
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    requested: list[types.Any] = [_ClaimsStr(), 'sep']
    assert isinstance(requested[0], str)
    import_.import_global('os.path', requested, locals_={}, globals_=globals_)
    assert globals_ == {'__name__': __name__, 'sep': os.sep}


def test_import_global_largest_level_is_passed_on() -> None:
    """Leave a level that fits to the import system."""
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ImportError, match='beyond top-level package'):
        import_.import_global(
            'os', ['sep'], locals_={}, globals_=globals_, level=2**31 - 1
        )

    import_.import_global(
        'os', ['sep'], locals_={}, globals_=globals_, level=0
    )
    assert globals_['sep'] == os.sep


@pytest.mark.parametrize(
    'name',
    [
        'collections.OrderedDict',
        'sys.maxsize',
        'os.path.join',
        'os.path.sep.upper',
        'os.environ',
    ],
)
def test_import_global_target_that_is_not_a_module(name: str) -> None:
    """Raise ``ImportError`` for a name that ends at another object (S17).

    4.2.2 copied the public attributes of that object into the scope, the
    methods of ``OrderedDict`` for one, or did nothing at all without an
    error.
    """
    globals_: types.Dict[str, types.Any] = {'__name__': __name__}
    with pytest.raises(ImportError, match=f'{name} is not a module'):
        import_.import_global(name, locals_={}, globals_=globals_)

    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_={}, globals_=globals_
    )
    assert type(error) is ImportError
    assert globals_ == {'__name__': __name__}


def test_import_global_relative_target_that_is_not_a_module() -> None:
    """Raise ``ImportError`` for a relative name that ends at a function."""
    globals_: types.Dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ImportError, match='is not a module'):
        import_.import_global(
            '.formatters.camel_to_underscore', locals_={}, globals_=globals_
        )

    assert globals_ == {'__package__': 'python_utils'}


def test_import_global_accepts_a_module_of_another_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep importing from an object that the import system has as a module.

    A module may replace itself in ``sys.modules`` with an object of
    another type. Whatever is registered there is a module to ``import``.
    """

    class Namespace:
        """A stand-in for a module that is an instance of a class."""

        spam: str = 'spam'
        eggs: types.Any = None

    package: ModuleType = ModuleType('python_utils_namespace_fixture')
    namespace: Namespace = Namespace()
    nested: Namespace = Namespace()
    package.__dict__['nested'] = nested
    namespace.eggs = nested
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, f'{package.__name__}.nested', nested)
    monkeypatch.setitem(sys.modules, 'python_utils_object_fixture', namespace)

    scope: dict[str, types.Any] = {}
    import_.import_global(
        'python_utils_object_fixture', locals_={}, globals_=scope
    )
    assert scope == {'spam': 'spam', 'eggs': nested}

    scope = {}
    import_.import_global(
        f'{package.__name__}.nested', ['spam'], locals_={}, globals_=scope
    )
    assert scope == {'spam': 'spam'}


class Replacement:
    """A stand-in for a module that replaced itself with an instance.

    Attributes:
        spam: A public name to import.
        alias: Another object, for a path that is an ordinary attribute.
    """

    spam: str = 'spam'
    alias: types.Any = None

    def __init__(self, name: str) -> None:
        """Store the name that a module has."""
        self.__name__: str = name


@pytest.fixture
def replaced(monkeypatch: pytest.MonkeyPatch) -> Replacement:
    """Register ``python_utils_replaced_fixture.nested`` as an instance.

    The top-level package is a module. Its ``alias`` attribute and that of
    the instance point to the same object, which ``sys.modules`` only holds
    as ``python_utils_replaced_fixture.nested``.
    """
    package: ModuleType = ModuleType('python_utils_replaced_fixture')
    package.__dict__['__path__'] = []
    nested: Replacement = Replacement(f'{package.__name__}.nested')
    nested.alias = nested
    package.__dict__['nested'] = nested
    package.__dict__['alias'] = nested
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, nested.__name__, nested)
    return nested


@pytest.mark.parametrize(
    'name',
    [
        'python_utils_replaced_fixture.alias',
        'python_utils_replaced_fixture.nested.alias',
        'python_utils_replaced_fixture.nested.alias.alias',
    ],
)
def test_import_global_alias_of_a_replaced_module(
    replaced: Replacement, name: str
) -> None:
    """Raise ``ImportError`` for an attribute that aliases a module (R4-05).

    The object is registered in ``sys.modules``, but not under the name
    that is imported, so that name is an ordinary attribute.
    """
    scope: dict[str, types.Any] = {}
    with pytest.raises(ImportError, match=f'{name} is not a module'):
        import_.import_global(name, ['spam'], locals_={}, globals_=scope)

    assert scope == {}

    import_.import_global(
        'python_utils_replaced_fixture.nested',
        ['spam'],
        locals_={},
        globals_=scope,
    )
    assert scope == {'spam': 'spam'}


def test_import_global_alias_in_the_existing_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raise ``ImportError`` for the alias that the review names (R4-05).

    ``python_utils_object_fixture.eggs`` is the object that ``sys.modules``
    holds as ``python_utils_namespace_fixture.nested`` only.
    """

    class Namespace:
        """A stand-in for a module that is an instance of a class."""

        spam: str = 'spam'
        eggs: types.Any = None

    package: ModuleType = ModuleType('python_utils_namespace_fixture')
    namespace: Namespace = Namespace()
    nested: Namespace = Namespace()
    package.__dict__['nested'] = nested
    namespace.eggs = nested
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, f'{package.__name__}.nested', nested)
    monkeypatch.setitem(sys.modules, 'python_utils_object_fixture', namespace)

    scope: dict[str, types.Any] = {}
    with pytest.raises(ImportError, match='eggs is not a module'):
        import_.import_global(
            'python_utils_object_fixture.eggs',
            ['spam'],
            locals_={},
            globals_=scope,
        )

    assert scope == {}


class Spec:
    """A module spec that only knows its parent package."""

    parent: str = 'python_utils_replaced_fixture'


@pytest.mark.parametrize(
    'globals_',
    [
        {'__package__': 'python_utils_replaced_fixture'},
        {'__spec__': Spec()},
        {'__package__': None, '__spec__': Spec()},
        {'__name__': 'python_utils_replaced_fixture', '__path__': []},
        {'__name__': 'python_utils_replaced_fixture.spam'},
    ],
    ids=lambda globals_: '+'.join(globals_),
)
def test_import_global_relative_replaced_module(
    replaced: Replacement, globals_: dict[str, types.Any]
) -> None:
    """Find a replaced module under its relative name (R4-05).

    The name is resolved against the package of the scope, which Python
    takes from ``__package__``, from ``__spec__`` or from ``__name__``.
    An alias next to it stays an ordinary attribute.
    """
    scope: dict[str, types.Any] = dict(globals_)
    import_.import_global('.nested', ['spam'], locals_={}, globals_=scope)
    assert scope == {**globals_, 'spam': 'spam'}

    scope = dict(globals_)
    with pytest.raises(ImportError, match='is not a module'):
        import_.import_global(
            '.nested.alias', ['spam'], locals_={}, globals_=scope
        )

    assert scope == globals_


def test_import_global_relative_replaced_module_two_levels_up(
    replaced: Replacement,
) -> None:
    """Resolve a multi-dot name to a replaced module as well (R4-05)."""
    package: str = 'python_utils_replaced_fixture.eggs.bacon'
    scope: dict[str, types.Any] = {'__package__': package}
    import_.import_global('...nested', ['spam'], locals_={}, globals_=scope)
    assert scope == {'__package__': package, 'spam': 'spam'}

    scope = {'__package__': package}
    with pytest.raises(ImportError, match='is not a module'):
        import_.import_global(
            '...nested.alias', ['spam'], locals_={}, globals_=scope
        )

    assert scope == {'__package__': package}


def test_import_global_target_that_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raise ``ImportError`` for a name that ends at ``None`` (S17).

    ``sys.modules`` holds ``None`` for a name whose import is blocked, which
    does not make ``None`` a module.
    """
    module: ModuleType = ModuleType('python_utils_none_fixture')
    module.__dict__['nothing'] = None
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setitem(sys.modules, 'python_utils_blocked_fixture', None)
    scope: dict[str, types.Any] = {}
    with pytest.raises(ImportError, match='nothing is not a module'):
        import_.import_global(
            f'{module.__name__}.nothing', locals_={}, globals_=scope
        )

    assert scope == {}


@pytest.fixture
def pretender(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Register ``python_utils_pretender_fixture.sub`` and return it.

    Its ``fake`` is a ``Mock`` with the module type as its spec, so
    ``isinstance`` takes it for a module, and ``sys.modules`` does not hold
    it. Its ``real`` is an unregistered instance of a subclass of the module
    type.
    """
    from unittest import mock

    class Lazy(ModuleType):
        """A subclass of the module type, as a lazy loader makes."""

    package: ModuleType = ModuleType('python_utils_pretender_fixture')
    package.__dict__['__path__'] = []
    module: ModuleType = ModuleType(f'{package.__name__}.sub')
    package.__dict__['sub'] = module
    module.__dict__['fake'] = mock.Mock(spec=ModuleType)
    real: Lazy = Lazy(f'{module.__name__}.real')
    real.__dict__['spam'] = 'spam'
    module.__dict__['real'] = real
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.mark.parametrize(
    ('name', 'globals_'),
    [
        ('python_utils_pretender_fixture.sub.fake', {'__name__': __name__}),
        ('.sub.fake', {'__package__': 'python_utils_pretender_fixture'}),
    ],
)
def test_import_global_object_that_reports_the_module_class(
    pretender: ModuleType, name: str, globals_: dict[str, types.Any]
) -> None:
    """Raise ``ImportError`` for an object that only claims to be a module.

    ``isinstance`` honours the ``__class__`` that an object reports, so a
    ``Mock`` with the module type as its spec passed the check and its
    public methods, ``assert_called`` among them, were copied into the
    scope. The type of the object decides (S17, review PR4-R5-02).
    """
    scope: dict[str, types.Any] = dict(globals_)
    with pytest.raises(ImportError, match=f'{name} is not a module'):
        import_.import_global(name, locals_={}, globals_=scope)

    assert scope == globals_

    # A scope of its own, so that the comparison is not the one above.
    caught: dict[str, types.Any] = dict(globals_)
    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_={}, globals_=caught
    )
    assert type(error) is ImportError
    assert caught == globals_

    real_name: str = name.replace('fake', 'real')
    import_.import_global(real_name, locals_={}, globals_=scope)
    assert scope == {**globals_, 'spam': 'spam'}


def test_import_global_registered_object_that_reports_the_module_class(
    pretender: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep importing from the object that ``sys.modules`` holds by name.

    The ``Mock`` is a module to the import system once it is registered
    under the name that is imported, like any other replacement.
    """
    name: str = f'{pretender.__name__}.fake'
    fake: types.Any = pretender.__dict__['fake']
    fake.spam = 'spam'
    monkeypatch.setitem(sys.modules, name, fake)
    scope: dict[str, types.Any] = {}
    import_.import_global(name, ['spam'], locals_={}, globals_=scope)
    assert scope == {'spam': 'spam'}


@pytest.mark.parametrize(
    ('name', 'globals_'),
    [
        (
            'python_utils_pretender_fixture.sub.fake.nope',
            {'__name__': __name__},
        ),
        ('.sub.fake.nope', {'__package__': 'python_utils_pretender_fixture'}),
    ],
)
def test_import_global_missing_descendant_of_a_module_pretender(
    pretender: ModuleType, name: str, globals_: dict[str, types.Any]
) -> None:
    """Raise ``ImportError`` below an object that claims to be a module.

    The step to a submodule took the ``Mock`` for a module through
    ``isinstance`` and read its ``__name__``, which the ``Mock`` does not
    have, so its ``AttributeError`` escaped ``exceptions=ImportError``.
    The type decides there as well (S17, review PR4-R6-04).
    """
    scope: dict[str, types.Any] = dict(globals_)
    missing: str = re.escape(name.lstrip('.'))
    with pytest.raises(ImportError, match=f'No module named {missing}$'):
        import_.import_global(name, locals_={}, globals_=scope)

    error: types.Any = import_.import_global(
        name, exceptions=ImportError, locals_={}, globals_=scope
    )
    assert type(error) is ImportError
    assert scope == globals_


@pytest.mark.parametrize(
    ('name', 'globals_'),
    [
        ('python_utils_pretender_fixture.sub.fake', {'__name__': __name__}),
        ('.sub.fake', {'__package__': 'python_utils_pretender_fixture'}),
    ],
)
def test_import_global_missing_descendant_of_a_registered_replacement(
    pretender: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    globals_: dict[str, types.Any],
) -> None:
    """Look submodules of a registered replacement up by the name used.

    The ``Mock`` that ``sys.modules`` holds under the imported name is a
    module to the import system, and its submodules are found under that
    name, not under a ``__name__`` that the ``Mock`` does not have. A
    missing one raises the requested ``ImportError`` (S17, review
    PR4-R6-04).
    """
    absolute: str = f'{pretender.__name__}.fake'
    monkeypatch.setitem(sys.modules, absolute, pretender.__dict__['fake'])
    child: ModuleType = ModuleType(f'{absolute}.child')
    child.__dict__['spam'] = 'spam'
    monkeypatch.setitem(sys.modules, child.__name__, child)
    scope: dict[str, types.Any] = dict(globals_)
    import_.import_global(f'{name}.child', locals_={}, globals_=scope)
    assert scope == {**globals_, 'spam': 'spam'}

    scope = dict(globals_)
    missing: str = re.escape(f'{name}.nope'.lstrip('.'))
    with pytest.raises(ImportError, match=f'No module named {missing}$'):
        import_.import_global(f'{name}.nope', locals_={}, globals_=scope)

    error: types.Any = import_.import_global(
        f'{name}.nope', exceptions=ImportError, locals_={}, globals_=scope
    )
    assert type(error) is ImportError
    assert scope == globals_


class ChangingSpec:
    """A module spec whose parent is another answer on every read.

    Attributes:
        parents: The answers, in order. A read after the last one raises.
        reads: How many times ``parent`` was read.
    """

    def __init__(self, *parents: str) -> None:
        """Store the answers to hand out."""
        self.parents: tuple[str, ...] = parents
        self.reads: int = 0

    @property
    def parent(self) -> str:
        """Return the next answer."""
        self.reads += 1
        if self.reads > len(self.parents):
            raise RuntimeError('the parent was read again')

        return self.parents[self.reads - 1]


@pytest.mark.parametrize('package', [None, 'python_utils'])
def test_import_global_reads_the_package_of_a_scope_once(
    package: str | None,
) -> None:
    """Resolve a relative name against one read of the scope (PR4-R3-05).

    The package that a relative import starts from was read again after
    the module had been imported, for the name in ``sys.modules``. A
    ``__spec__.parent`` that answers once and then raises failed a
    successful import of a real module, for which that name is not needed.
    """
    spec: ChangingSpec = ChangingSpec('python_utils')
    scope: dict[str, types.Any] = {
        '__name__': 'python_utils.spam',
        '__package__': package,
        '__spec__': spec,
    }
    import_.import_global(
        '.formatters', ['camel_to_underscore'], ImportError, {}, scope
    )
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore
    assert spec.reads == 1


def test_import_global_relative_replaced_module_with_a_changing_spec(
    replaced: Replacement,
) -> None:
    """Look a replaced module up under the package of the import (PR4-R3-05).

    A second read of a changing ``__spec__.parent`` named another package
    for ``sys.modules`` than the import had used, and the replaced module
    counted as an attribute.
    """
    spec: ChangingSpec = ChangingSpec('python_utils_replaced_fixture', 'eggs')
    scope: dict[str, types.Any] = {'__spec__': spec}
    import_.import_global('.nested', ['spam'], ImportError, {}, scope)
    assert scope == {'__spec__': spec, 'spam': 'spam'}
    assert spec.reads == 1

    spec = ChangingSpec('python_utils_replaced_fixture', 'eggs')
    scope = {'__spec__': spec}
    error: object = import_.import_global(
        '.nested.alias', ['spam'], ImportError, {}, scope
    )
    assert isinstance(error, ImportError)
    assert scope == {'__spec__': spec}
    assert spec.reads == 1


#: What an import hook saw: the name, the level and the scope it got.
HookCall: types.TypeAlias = tuple[str, int, dict[str, types.Any]]


def watch_imports(monkeypatch: pytest.MonkeyPatch) -> list[HookCall]:
    """Replace ``builtins.__import__`` with a hook that notes every call.

    The hook reads ``globals['__name__']``, as a hook that routes imports
    by the importing module does, and then imports as Python would.

    Returns:
        The calls of the hook, in order, with a copy of their scope.
    """
    calls: list[HookCall] = []
    real: types.Callable[..., ModuleType] = builtins.__import__

    def hook(
        name: str,
        globals: dict[str, types.Any] | None = None,
        locals: dict[str, types.Any] | None = None,
        fromlist: types.Sequence[str] = (),
        level: int = 0,
    ) -> ModuleType:
        """Note the call with the name of the importing module."""
        assert globals is not None
        assert isinstance(globals['__name__'], str)
        calls.append((name, level, dict(globals)))
        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, '__import__', hook)
    return calls


@pytest.mark.parametrize(
    'scope',
    [
        {'__name__': 'python_utils.spam', '__package__': 'python_utils'},
        {'__name__': 'python_utils.spam', '__spec__': None},
        {'__name__': 'python_utils', '__path__': []},
    ],
    ids=['package', 'name', 'path'],
)
def test_import_global_relative_hands_the_scope_to_an_import_hook(
    monkeypatch: pytest.MonkeyPatch, scope: dict[str, types.Any]
) -> None:
    """Show an import hook the scope of a relative import (PR4-R4-04).

    The relative path passed only ``{'__package__': package}`` to
    ``__import__``, so a hook that reads ``globals['__name__']`` failed
    where the absolute spelling of the same import worked. The hook now
    gets a copy of the scope with the package that was resolved once, and
    the scope of the caller only gains the imported names.
    """
    scope['marker'] = 'eggs'
    original: dict[str, types.Any] = dict(scope)
    calls: list[HookCall] = watch_imports(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], ImportError, {}, scope
    )
    import_.import_global(
        'python_utils.formatters',
        ['camel_to_underscore'],
        ImportError,
        {},
        scope,
    )

    relative, absolute = [
        call for call in calls if call[2].get('marker') == 'eggs'
    ]
    assert relative[:2] == ('formatters', 1)
    assert relative[2] == {**original, '__package__': 'python_utils'}
    assert absolute[:2] == ('python_utils', 0)
    assert absolute[2]['__name__'] == relative[2]['__name__']
    assert scope == {
        **original,
        'camel_to_underscore': formatters.camel_to_underscore,
    }


def test_import_global_relative_import_hook_and_a_changing_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Give an import hook the scope and still read the spec once.

    The copy of the scope that the import gets holds the package that was
    resolved, and a view of the spec whose ``parent`` is that package, so
    the import system does not read the parent of the spec a second time
    to compare the two (PR4-R4-04, PR4-R3-05, PR4-R5-01).
    """
    spec: ChangingSpec = ChangingSpec('python_utils')
    scope: dict[str, types.Any] = {
        '__name__': 'python_utils.spam',
        '__spec__': spec,
    }
    calls: list[HookCall] = watch_imports(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], ImportError, {}, scope
    )
    (relative,) = [
        call
        for call in calls
        if call[2].get('__name__') == 'python_utils.spam'
    ]
    seen: dict[str, types.Any] = relative[2]
    assert seen.keys() == {'__name__', '__package__', '__spec__'}
    assert seen['__package__'] == 'python_utils'
    assert seen['__spec__'].parent == 'python_utils'
    assert scope['__spec__'] is spec
    assert spec.reads == 1


class LocatedSpec(ChangingSpec):
    """A changing spec with the metadata that a real spec carries.

    Attributes:
        name: The name of the module.
        origin: Where the module was loaded from.
        loader: The loader of the module.
    """

    name: str = 'python_utils.spam'
    origin: str = '/eggs/python_utils/spam.py'
    loader: object = object()


#: What a hook saw of the spec: the level, its origin, loader, name, parent.
SpecCall: types.TypeAlias = tuple[int, object, object, object, object]


def watch_specs(monkeypatch: pytest.MonkeyPatch) -> list[SpecCall]:
    """Replace ``builtins.__import__`` with a hook that reads the spec.

    The hook reads ``origin``, ``loader``, ``name`` and ``parent`` of
    ``globals['__spec__']``, as a hook that routes or authorises imports
    by where the importing module comes from does, for every import from
    ``python_utils.spam``.

    Returns:
        What the hook saw, per import, in order.
    """
    calls: list[SpecCall] = []
    real: types.Callable[..., ModuleType] = builtins.__import__

    def hook(
        name: str,
        globals: dict[str, types.Any] | None = None,
        locals: dict[str, types.Any] | None = None,
        fromlist: types.Sequence[str] = (),
        level: int = 0,
    ) -> ModuleType:
        """Note what the spec of the importing module says."""
        if globals is not None and globals.get('__name__') == (
            'python_utils.spam'
        ):
            spec: types.Any = globals['__spec__']
            calls.append(
                (level, spec.origin, spec.loader, spec.name, spec.parent)
            )

        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, '__import__', hook)
    return calls


def test_import_global_relative_import_hook_reads_the_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Show an import hook the spec of the importing module (PR4-R5-01).

    The copy of the scope for a relative import had ``None`` as its
    ``__spec__``, so a hook that reads ``globals['__spec__'].origin`` failed
    where the absolute spelling of the same import worked. The hook now
    sees what the spec of the caller says.
    """
    import importlib.machinery

    loader: object = object()
    spec: importlib.machinery.ModuleSpec = importlib.machinery.ModuleSpec(
        'python_utils.spam', typing.cast(types.Any, loader), origin='/spam.py'
    )
    scope: dict[str, types.Any] = {
        '__name__': 'python_utils.spam',
        '__spec__': spec,
    }
    calls: list[SpecCall] = watch_specs(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], ImportError, {}, scope
    )
    import_.import_global(
        'python_utils.formatters',
        ['camel_to_underscore'],
        ImportError,
        {},
        scope,
    )
    relative, absolute = calls
    assert relative == (
        1,
        '/spam.py',
        loader,
        'python_utils.spam',
        'python_utils',
    )
    assert absolute == (0, *relative[1:])
    assert scope['__spec__'] is spec
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore


@pytest.mark.parametrize('package', [None, 'python_utils'])
def test_import_global_relative_import_hook_reads_a_changing_spec(
    monkeypatch: pytest.MonkeyPatch, package: str | None
) -> None:
    """Show a hook the spec and still read its parent once (PR4-R5-01).

    The parent that the hook and the import system see is the package that
    was resolved once, and every other attribute is that of the spec.
    """
    spec: LocatedSpec = LocatedSpec('python_utils')
    scope: dict[str, types.Any] = {
        '__name__': 'python_utils.spam',
        '__package__': package,
        '__spec__': spec,
    }
    calls: list[SpecCall] = watch_specs(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], ImportError, {}, scope
    )
    assert calls == [
        (1, spec.origin, spec.loader, spec.name, 'python_utils'),
    ]
    assert spec.reads == 1
    assert scope['__spec__'] is spec
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore


class FixedSpec:
    """A module spec whose parent may be read any number of times.

    PyPy reads the parent of the spec once more for the message of its
    warning, so the native import of ``native_warnings`` gets this spec.
    """

    def __init__(self, parent: str) -> None:
        """Store the parent."""
        self.parent: str = parent


def native_warnings(
    scope: dict[str, types.Any],
) -> list[tuple[type[Warning], str]]:
    """Return what a native relative import of the formatters warns.

    Python 3.12 and later warn with ``DeprecationWarning`` where earlier
    versions and PyPy warn with ``ImportWarning``, and PyPy adds the two
    values to the message, so the expectation is taken from the running
    interpreter itself.

    Args:
        scope: The globals of the import, which it does not change.

    Returns:
        The category and the message of every warning, in order.
    """
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        __import__('formatters', dict(scope), {}, ['camel_to_underscore'], 1)

    return [(warning.category, str(warning.message)) for warning in caught]


def test_import_global_spec_that_differs_warns_once() -> None:
    """Warn once, as Python does, when ``__package__`` and the spec disagree.

    ``import_global`` warned with its own ``ImportWarning``, where Python
    3.12 and later warn with ``DeprecationWarning`` (PR4-R6-03). The
    import system now compares ``__package__`` with the parent of the
    spec as it was read once and gives its own warning.
    """
    import warnings

    expected: list[tuple[type[Warning], str]] = native_warnings(
        {'__package__': 'python_utils', '__spec__': FixedSpec('eggs')}
    )
    assert len(expected) == 1
    spec: LocatedSpec = LocatedSpec('eggs')
    scope: dict[str, types.Any] = {
        '__package__': 'python_utils',
        '__spec__': spec,
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        import_.import_global(
            '.formatters', ['camel_to_underscore'], ImportError, {}, scope
        )

    assert [
        (warning.category, str(warning.message)) for warning in caught
    ] == expected
    assert spec.reads == 1


def test_import_global_spec_that_differs_under_warnings_as_errors() -> None:
    """Stop the import where Python stops it with ``-W error``.

    ``-W error::DeprecationWarning`` stopped this import in 4.2.2 on Python
    3.12 and later, and ``import_global`` went on with its own
    ``ImportWarning`` (PR4-R6-03). The category is that of the running
    interpreter.
    """
    import warnings

    ((category, _),) = native_warnings(
        {'__package__': 'python_utils', '__spec__': FixedSpec('eggs')}
    )
    spec: LocatedSpec = LocatedSpec('eggs')
    scope: dict[str, types.Any] = {
        '__package__': 'python_utils',
        '__spec__': spec,
    }
    with warnings.catch_warnings():
        warnings.simplefilter('error', category)
        with pytest.raises(category):
            import_.import_global(
                '.formatters', ['camel_to_underscore'], ImportError, {}, scope
            )

    assert scope == {'__package__': 'python_utils', '__spec__': spec}
    assert spec.reads == 1


@pytest.mark.parametrize(
    'scope',
    [
        {'__name__': 'python_utils.spam'},
        {'__name__': 'python_utils', '__path__': []},
        {'__name__': 'python_utils.spam', '__package__': None},
    ],
    ids=['name', 'path', 'no package'],
)
def test_import_global_scope_without_package_warns_as_python_does(
    scope: dict[str, types.Any],
) -> None:
    """Warn from ``import_global`` itself, as the import system did.

    Without ``__package__`` and ``__spec__`` the package comes from
    ``__name__`` with the ``ImportWarning`` of the import system, which
    4.2.2 got from its ``__import__`` call in ``import_global``. The
    warning of ``import_global`` named the frame of its caller instead,
    so a filter for the module ``python_utils.import_`` missed it
    (PR4-R6-03).
    """
    import warnings

    expected: list[tuple[type[Warning], str]] = native_warnings(scope)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        import_.import_global(
            '.formatters', ['camel_to_underscore'], ImportError, {}, scope
        )

    assert [
        (warning.category, str(warning.message)) for warning in caught
    ] == expected
    assert [warning.filename for warning in caught] == [import_.__file__]


class OddSpec:
    """A module spec whose parent is not a string."""

    parent: int = 5


@pytest.mark.parametrize(
    'globals_',
    [
        {'__package__': 5},
        {'__spec__': OddSpec()},
        {'__name__': 5, '__path__': []},
    ],
    ids=['package', 'spec', 'name'],
)
def test_import_global_package_that_is_not_a_string(
    globals_: dict[str, types.Any],
) -> None:
    """Raise the error of ``__import__`` for a package that is no string.

    The package is read before the import (PR4-R3-05), with the checks
    that the import system makes on it.
    """
    with pytest.raises(TypeError):
        __import__('formatters', dict(globals_), {}, ['spam'], 1)

    with pytest.raises(TypeError):
        import_.import_global(
            '.formatters', ['spam'], ImportError, {}, dict(globals_)
        )


def test_import_global_package_that_differs_from_the_spec() -> None:
    """Warn as Python does when ``__package__`` and the spec disagree.

    ``__package__`` wins, and ``__spec__.parent`` is read once for the
    comparison (PR4-R3-05), with the category of the running interpreter
    (PR4-R6-03).
    """
    ((category, _),) = native_warnings(
        {'__package__': 'python_utils', '__spec__': FixedSpec('eggs')}
    )
    spec: ChangingSpec = ChangingSpec('eggs')
    scope: dict[str, types.Any] = {
        '__package__': 'python_utils',
        '__spec__': spec,
    }
    with pytest.warns(category):
        import_.import_global(
            '.formatters', ['camel_to_underscore'], ImportError, {}, scope
        )

    assert scope['camel_to_underscore'] is formatters.camel_to_underscore
    assert spec.reads == 1


class LoudText(str):
    """A text whose own conversions record and raise (R9-ERROR-01)."""

    __slots__ = ()
    calls: typing.ClassVar[list[str]] = []

    def __format__(self, spec: str) -> str:
        """Record the call and fail."""
        LoudText.calls.append('__format__')
        raise RuntimeError('__format__')

    def __str__(self) -> str:
        """Record the call and fail."""
        LoudText.calls.append('__str__')
        raise RuntimeError('__str__')

    def __repr__(self) -> str:
        """Record the call and fail."""
        LoudText.calls.append('__repr__')
        raise RuntimeError('__repr__')


def test_import_global_messages_run_no_code_of_the_caller() -> None:
    """Build every message from stored values only (R9-ERROR-01).

    The type of a name or a level was named through an attribute lookup
    that a metaclass intercepts, and a name that is a ``str`` subclass was
    written through its own ``__format__``.
    """
    from _python_utils_tests.test_shown import Calls, hostile

    calls: Calls = Calls()

    class Meta(type):
        """A metaclass whose lookups record and raise once armed."""

        def __getattribute__(cls, name: str) -> typing.Any:
            if calls.armed:
                calls.names.append(name)
                raise RuntimeError(name)
            return super().__getattribute__(name)

    odd: object = Meta('Odd', (), {})()
    level: object = hostile(float, calls, 'Level')(1.5)
    target: str = LoudText('collections.OrderedDict')
    LoudText.calls.clear()
    calls.armed = True
    with pytest.raises(TypeError) as caught:
        import_.import_global(typing.cast(str, odd), locals_={}, globals_={})
    assert str(caught.value) == 'name must be a str, got Odd: <Odd object>'
    with pytest.raises(TypeError) as caught:
        import_.import_global(
            'os', locals_={}, globals_={}, level=typing.cast(int, level)
        )
    assert str(caught.value) == 'level must be an int, got Level: 1.5'
    calls.armed = False
    with pytest.raises(ImportError) as not_a_module:
        import_.import_global(target, locals_={}, globals_={})
    assert str(not_a_module.value) == 'collections.OrderedDict is not a module'
    assert calls.names == []
    assert LoudText.calls == []


def hostile_import_error(base: type[ImportError], calls: list[str]) -> type:
    """Return a subclass of ``base`` whose ``name`` and ``__str__`` record.

    They raise until ``calls`` holds ``'disarm'``, so that a failing test
    can still be reported.

    Args:
        base: ``ImportError`` or ``ModuleNotFoundError``.
        calls: Where the calls are recorded.

    Returns:
        The subclass.
    """

    def name(self: object) -> str:
        if 'disarm' in calls:
            return 'disarmed'
        calls.append('name')
        raise RuntimeError('name')

    def text(self: object) -> str:
        if 'disarm' in calls:
            return 'disarmed'
        calls.append('__str__')
        raise RuntimeError('__str__')

    return type(
        'HookError', (base,), {'name': property(name), '__str__': text}
    )


@pytest.mark.parametrize(
    ('stored', 'raised'),
    [
        ('os.python_utils_spam', ImportError),
        (5, ModuleNotFoundError),
    ],
    ids=['submodule', 'not a text'],
)
def test_import_global_reads_a_missing_name_without_the_error_class(
    monkeypatch: pytest.MonkeyPatch,
    stored: object,
    raised: type[BaseException],
) -> None:
    """Read the missing module of an import hook's error safely (R9-ERROR-01).

    The name was read through the error itself, so a property of the
    error class of an import hook ran and its error replaced the answer.
    A name that is not a text matches no submodule, and the error of the
    hook is passed on.
    """
    import importlib

    calls: list[str] = []
    error_class: type = hostile_import_error(ModuleNotFoundError, calls)

    def fail(name: str, package: str | None = None) -> typing.NoReturn:
        raise error_class('missing', name=stored)

    monkeypatch.setattr(importlib, 'import_module', fail)
    try:
        with pytest.raises(raised) as caught:
            import_.import_global(
                'os.python_utils_spam', locals_={}, globals_={}
            )
    finally:
        calls.append('disarm')

    assert issubclass(type(caught.value), raised)
    assert calls == ['disarm']


@pytest.mark.parametrize(
    ('argument', 'message'),
    [('beyond the top', 'beyond the top'), (5, '<HookError object>')],
    ids=['text', 'not a text'],
)
def test_import_global_multi_dot_error_without_the_error_class(
    monkeypatch: pytest.MonkeyPatch, argument: object, message: str
) -> None:
    """Pass on the message of an import hook's error safely (R9-ERROR-01).

    A multi-dot name that failed with a plain ``ImportError`` was raised
    again as ``ModuleNotFoundError`` with ``str(error)``, which ran the
    ``__str__`` of the error class of an import hook.
    """
    calls: list[str] = []
    error_class: type = hostile_import_error(ImportError, calls)

    def fail(*args: object, **kwargs: object) -> typing.NoReturn:
        raise error_class(argument)

    monkeypatch.setattr(builtins, '__import__', fail)
    try:
        with pytest.raises(ModuleNotFoundError) as caught:
            import_.import_global(
                '..spam', locals_={}, globals_={'__package__': 'spam.eggs'}
            )
    finally:
        monkeypatch.undo()
        calls.append('disarm')

    assert caught.value.msg == message
    assert calls == ['disarm']


class _ClaimsNotFoundError(ImportError):
    """An ``ImportError`` that claims ``ModuleNotFoundError`` as its class."""

    __class__: typing.Any = ModuleNotFoundError


def test_import_global_multi_dot_error_by_its_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raise ``ModuleNotFoundError`` for a plain ``ImportError`` (PR4-R9-9).

    Whether the error of a multi-dot name is a ``ModuleNotFoundError``
    already was asked with ``isinstance``, which believes ``__class__``,
    so this plain ``ImportError`` of an import hook was passed on as it
    was.
    """

    def fail(*args: object, **kwargs: object) -> typing.NoReturn:
        raise _ClaimsNotFoundError('beyond the top')

    monkeypatch.setattr(builtins, '__import__', fail)
    try:
        with pytest.raises(ModuleNotFoundError) as caught:
            import_.import_global(
                '..spam', locals_={}, globals_={'__package__': 'spam.eggs'}
            )
    finally:
        monkeypatch.undo()

    assert type(caught.value) is ModuleNotFoundError
    assert caught.value.msg == 'beyond the top'
    assert type(caught.value.__cause__) is _ClaimsNotFoundError


@pytest.mark.parametrize('names', [None, ['spam', 'eggs']])
def test_import_global_lists_names_by_the_dir_of_a_module(
    monkeypatch: pytest.MonkeyPatch, names: list[str] | None
) -> None:
    """Take the names that a ``__dir__`` of the module lists, as 4.2.2 did.

    A plain module is read from its namespace without ``dir()``, which
    gives the same names only when the module has no ``__dir__``.
    """
    module_name = 'python_utils_dir_fixture'
    module = ModuleType(module_name)
    module.__dict__.update(spam=1, eggs=2)
    module.__dict__['__dir__'] = lambda: ['eggs']
    monkeypatch.setitem(sys.modules, module_name, module)
    scope: dict[str, types.Any] = {}
    import_.import_global(module_name, names, locals_={}, globals_=scope)
    assert scope == {'eggs': 2}


class _MappingScope(collections.abc.MutableMapping[str, object]):
    """A global scope that is a mapping but no ``dict``."""

    def __init__(self, **values: object) -> None:
        self.data: dict[str, object] = dict(values)

    def __getitem__(self, key: str) -> object:
        return self.data[key]

    def __setitem__(self, key: str, value: object) -> None:
        self.data[key] = value

    def __delitem__(self, key: str) -> None:
        del self.data[key]

    def __iter__(self) -> typing.Iterator[str]:
        return iter(self.data)

    def __len__(self) -> int:
        return len(self.data)


@pytest.mark.parametrize(
    ('name', 'level', 'values'),
    [
        ('.import_', -1, {'__package__': 'python_utils'}),
        ('.import_', -1, {'__name__': 'python_utils.spam'}),
        ('.import_', -1, {}),
        ('os', 1, {'__package__': 'python_utils'}),
    ],
    ids=['package', 'name', 'empty', 'level'],
)
def test_import_global_relative_needs_a_dict_scope(
    name: str, level: int, values: dict[str, object]
) -> None:
    """Reject a relative import from a scope that is no dict (PR4-R9-10).

    ``__import__`` raises ``TypeError: globals must be a dict`` for a
    relative import, as 4.2.2 did. The branch read the scope as a mapping
    and imported from a copy of it, so the import succeeded.
    """
    scope: typing.Any = _MappingScope(**values)
    with pytest.raises(TypeError) as caught:
        import_.import_global(name, locals_={}, globals_=scope, level=level)
    assert str(caught.value) == 'globals must be a dict'
    assert scope.data == values


def _hooked_scope(calls: list[str], **values: object) -> dict[str, object]:
    """Return a ``dict`` subclass whose read methods note in ``calls``.

    The class is made with ``type`` so that its methods need not match
    the overloads of ``dict``.
    """
    #: The methods of ``dict``, called unbound on the subclass.
    base: typing.Any = dict

    def get(
        self: dict[str, object], key: str, default: object = None
    ) -> object:
        calls.append(f'get {key}')
        return base.get(self, key, default)

    def getitem(self: dict[str, object], key: str) -> object:
        calls.append(f'getitem {key}')
        return base.__getitem__(self, key)

    def contains(self: dict[str, object], key: object) -> bool:
        calls.append(f'contains {key}')
        found: bool = base.__contains__(self, key)
        return found

    def keys(self: dict[str, object]) -> object:
        calls.append('keys')
        return base.keys(self)

    def iterate(self: dict[str, object]) -> typing.Iterator[str]:
        calls.append('iter')
        names: typing.Iterator[str] = base.__iter__(self)
        return names

    scope_class: type = type(
        '_HookedScope',
        (dict,),
        {
            'get': get,
            '__getitem__': getitem,
            '__contains__': contains,
            'keys': keys,
            '__iter__': iterate,
        },
    )
    scope: dict[str, object] = scope_class(values)
    return scope


@pytest.mark.parametrize(
    'values',
    [
        {'__package__': 'python_utils'},
        {'__name__': 'python_utils.spam'},
        {'__name__': 'python_utils', '__path__': []},
        {'__spec__': SimpleNamespace(parent='python_utils')},
    ],
    ids=['package', 'name', 'name and path', 'spec'],
)
def test_import_global_reads_a_dict_subclass_scope_as_a_dict(
    values: dict[str, object],
) -> None:
    """Read the scope of a relative import as ``__import__`` does (PR4-R9-12).

    ``__import__`` reads the package, spec and name of a ``dict`` subclass
    with the methods of ``dict``, so 4.2.2 ran none of the subclass. The
    branch called its ``get``, ``__getitem__``, ``__contains__`` and
    ``keys`` to resolve the package and to copy the scope.
    """
    calls: list[str] = []
    scope: dict[str, object] = _hooked_scope(calls, **values)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', ImportWarning)
        import_.import_global(
            '.import_', ['DummyError'], locals_={}, globals_=scope
        )

    assert calls == []
    imported: object = dict(scope.items())['DummyError']
    assert imported is import_.DummyError


def _refusing_scope(error: BaseException) -> dict[str, object]:
    """Return a ``dict`` subclass whose ``__setitem__`` raises ``error``."""

    def refuse(self: dict[str, object], key: str, value: object) -> None:
        raise error

    scope_class: type = type(
        '_RefusingScope', (dict,), {'__setitem__': refuse}
    )
    scope: dict[str, object] = scope_class()
    return scope


@pytest.mark.parametrize(
    ('name', 'error'),
    [
        ('os', AttributeError('read-only scope')),
        ('os', RuntimeError('read-only scope')),
        ('python_utils_lazy_write_fixture', AttributeError('read-only scope')),
        ('python_utils_lazy_write_fixture', RuntimeError('read-only scope')),
    ],
    ids=[
        'listed attribute',
        'listed runtime',
        'lazy attribute',
        'lazy runtime',
    ],
)
def test_import_global_passes_on_a_failing_write(
    monkeypatch: pytest.MonkeyPatch, name: str, error: BaseException
) -> None:
    """Propagate the error of the scope (PR85-R9-IMPORT-WRITE).

    The lookup of a name and its write to the scope shared one ``try``, so
    an ``AttributeError`` of the write, and any error of the write of a
    lazy export, was taken for a missing name and the name skipped. 4.2.2
    passed the error on for a listed name, and skipped the lazy export
    without an error (PR85-R15-LAZY-WRITE-CHANGELOG).
    """
    module = ModuleType('python_utils_lazy_write_fixture')
    module.__dict__['__all__'] = ['sep']

    def lazy(attribute: str) -> object:
        if attribute == 'sep':
            return '/'
        raise AttributeError(attribute)

    module.__dict__['__getattr__'] = lazy
    monkeypatch.setitem(sys.modules, module.__name__, module)
    scope: dict[str, object] = _refusing_scope(error)
    with pytest.raises(type(error), match='read-only scope'):
        import_.import_global(name, ['sep'], locals_={}, globals_=scope)


def test_import_global_multi_dot_error_with_a_raising_class() -> None:
    """Classify the error of a hook by its type (PR85-R9-ERROR-HOOK).

    The ``__class__`` property of this plain ``ImportError`` raises, and
    ``isinstance`` ran it before the stored message was read, so its
    ``RuntimeError`` replaced the ``ModuleNotFoundError``.
    """
    calls: list[str] = []

    def refuse(self: object) -> type:
        calls.append('__class__')
        raise RuntimeError('class refused')

    error_class: type = type(
        'RaisingClassError', (ImportError,), {'__class__': property(refuse)}
    )

    def fail(*args: object, **kwargs: object) -> typing.NoReturn:
        raise error_class('beyond the top')

    original: typing.Any = builtins.__import__
    builtins.__import__ = fail
    try:
        with pytest.raises(ModuleNotFoundError) as caught:
            import_.import_global(
                '..spam', locals_={}, globals_={'__package__': 'spam.eggs'}
            )
    finally:
        builtins.__import__ = original

    assert caught.value.msg == 'beyond the top'
    assert calls == []


class _BlindLevel(int):
    """An ``int`` whose comparisons all answer ``False``."""

    def __gt__(self, other: object) -> bool:
        return False

    def __lt__(self, other: object) -> bool:
        return False

    def __ge__(self, other: object) -> bool:
        return False

    def __le__(self, other: object) -> bool:
        return False


def test_import_global_limits_a_blind_level_under_a_relative_name() -> None:
    """Reject the level before the leading dot replaces it (PR85-R9-LEVEL).

    S18 asks for ``ValueError`` even when a leading dot replaces the
    level. The comparison of the subclass said the level was in range, and
    the dot replaced it with 1, so the import succeeded.
    """
    scope: dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ValueError, match='level must be at most 2147483647'):
        import_.import_global(
            '.formatters',
            level=_BlindLevel(2**31),
            locals_={},
            globals_=scope,
        )
    assert scope == {'__package__': 'python_utils'}


def test_import_global_package_of_a_str_subclass_with_a_lying_split(
    replaced: Replacement,
) -> None:
    """Resolve from the stored package text (PR85-R9-IMPORT-PACKAGE).

    The native import used the stored text of ``__package__``, and the
    second resolution for the registry asked the ``rsplit`` of the
    subclass, which answered ``['wrong']``, so a valid registered
    replacement raised ``ImportError``. The ``__name__`` fallback asked
    its ``rpartition`` in the same way.
    """

    def wrong_split(self: str, *args: object, **kwargs: object) -> list[str]:
        return ['wrong']

    def wrong_partition(self: str, separator: str) -> tuple[str, str, str]:
        return ('wrong', '.', 'x')

    lying: type = type(
        'LyingPackage',
        (str,),
        {'rsplit': wrong_split, 'rpartition': wrong_partition},
    )
    for scope in (
        {'__package__': lying('python_utils_replaced_fixture')},
        {'__name__': lying('python_utils_replaced_fixture.module')},
    ):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', ImportWarning)
            import_.import_global(
                '.nested', ['spam'], locals_={}, globals_=scope
            )
        assert scope['spam'] == 'spam'


class _WideLevel(int):
    """An int subclass for a level far beyond the limit."""


def test_import_global_sizes_a_level_before_it_is_copied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject a huge level without a copy of it (PR4-R9-ERROR-06).

    The level of an int subclass was copied with ``int.__add__`` before
    the limit was checked, a megabyte for a level that is refused at once.
    The limit is checked on the stored number first, through ``int``
    itself, so no method of the subclass runs.
    """
    copies: list[int] = record_int_copies(monkeypatch, import_)
    scope: dict[str, types.Any] = {'__package__': 'python_utils'}
    with pytest.raises(ValueError, match='level must be at most 2147483647'):
        import_.import_global(
            'formatters',
            level=_WideLevel(2**8_000_000),
            locals_={},
            globals_=scope,
        )
    assert copies == []
    import_.import_global(
        'formatters',
        ['camel_to_underscore'],
        locals_={},
        globals_=scope,
        level=_WideLevel(1),
    )
    assert copies == [1]


class _UnhashableName(str):
    """A name whose hash and comparison record their call and raise."""

    calls: typing.ClassVar[list[str]] = []

    def __hash__(self) -> int:
        self.calls.append('__hash__')
        raise TypeError('unhashable name')

    def __eq__(self, other: object) -> bool:
        self.calls.append('__eq__')
        raise TypeError('incomparable name')

    def __ne__(self, other: object) -> bool:
        self.calls.append('__ne__')
        raise TypeError('incomparable name')


def _names_module(
    monkeypatch: pytest.MonkeyPatch, namespace: dict[str, object]
) -> str:
    """Register a module with ``namespace`` and return its name."""
    module_name: str = 'python_utils_names_fixture'
    module: ModuleType = ModuleType(module_name)
    module.__dict__.update(namespace)
    monkeypatch.setitem(sys.modules, module_name, module)
    return module_name


def _lazy_eggs(name: str) -> str:
    """Answer ``eggs`` as a lazy export of a module."""
    if name == 'eggs':
        return 'lazy'
    raise AttributeError(name)


@pytest.mark.parametrize(
    ('namespace', 'modules', 'expected'),
    [
        pytest.param(
            {'eggs': 1},
            [_UnhashableName('eggs'), 'eggs', 5],
            {'eggs': 1},
            id='requested',
        ),
        pytest.param(
            {'eggs': 1, '__all__': [_UnhashableName('eggs')]},
            None,
            {'eggs': 1},
            id='__all__',
        ),
        pytest.param(
            {'__getattr__': _lazy_eggs, '__all__': [_UnhashableName('eggs')]},
            ['eggs'],
            {'eggs': 'lazy'},
            id='lazy export',
        ),
        pytest.param(
            {
                'eggs': 1,
                '__dir__': lambda: [_UnhashableName('eggs'), 'spam'],
            },
            None,
            {'eggs': 1},
            id='dir()',
        ),
        pytest.param(
            {
                'eggs': 1,
                '__dir__': lambda: [_UnhashableName('eggs')],
            },
            ['eggs'],
            {'eggs': 1},
            id='dir() listed',
        ),
    ],
)
def test_import_global_names_are_copied_before_they_are_hashed(
    monkeypatch: pytest.MonkeyPatch,
    namespace: dict[str, object],
    modules: list[typing.Any] | None,
    expected: dict[str, object],
) -> None:
    """Hash only the stored text of a name (PR85-R10-IMPORT-01).

    ``set(modules)`` hashed every requested name before a ``str`` subclass
    was copied to its stored text, so a subclass without a hash raised
    ``TypeError`` and one whose hash records ran caller code. The names of
    ``__all__`` and ``dir()`` went the same way. Every name is copied to a
    plain ``str`` first, and anything else that is no string is skipped,
    it is hashed.
    """
    calls: list[str] = []
    monkeypatch.setattr(_UnhashableName, 'calls', calls)
    module_name: str = _names_module(monkeypatch, namespace)
    scope: dict[str, typing.Any] = {}
    result: object = import_.import_global(
        module_name, modules, locals_={}, globals_=scope
    )
    assert (result, scope, calls) == (None, expected, [])


#: `dict`, whose methods read a subclass from its storage.
_DICT: typing.Any = dict


class _FlakyKey:
    """A key whose hash works when it is stored and raises once armed."""

    def __init__(self, calls: list[str]) -> None:
        """Start unarmed, recording into ``calls``."""
        self.calls: list[str] = calls
        self.armed: bool = False

    def __hash__(self) -> int:
        if self.armed:
            self.calls.append('__hash__')
            raise RuntimeError('hash of an unrelated key')
        return 1


class _RecordingKey(str):
    """A key of a ``str`` subclass whose hash records once armed."""

    calls: typing.ClassVar[list[str]] = []
    armed: typing.ClassVar[bool] = False

    def __hash__(self) -> int:
        if _RecordingKey.armed:
            self.calls.append('__hash__')
        return str.__hash__(self)


@pytest.mark.parametrize('kind', ['dict', 'subclass', 'hooked subclass'])
def test_import_global_relative_scope_ignores_unrelated_keys(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Copy a scope without hashing its keys again (PR85-R10-IMPORT-02).

    The scope of a relative import was copied with
    ``dict(dict.items(scope))``, which hashes every key again, so an
    unrelated key whose hash fails made a valid relative import fail, where
    4.2.2 passed the scope itself to ``__import__``. A ``dict`` is copied
    with its stored hashes. A subclass, whose own methods are never asked
    (PR4-R9-12), is copied from its storage with every string key as the
    text it stores, and without the keys that are no string.
    """
    calls: list[str] = []
    monkeypatch.setattr(_RecordingKey, 'calls', calls)
    flaky: _FlakyKey = _FlakyKey(calls)
    values: dict[typing.Any, object] = {
        '__name__': 'python_utils.spam',
        '__package__': 'python_utils',
        flaky: 'unrelated',
        _RecordingKey('marker'): 'eggs',
    }
    scope: dict[typing.Any, object]
    if kind == 'dict':
        scope = values
    elif kind == 'subclass':
        scope = type('_Scope', (dict,), {})(values)
    else:
        scope = _hooked_scope(calls, __package__='python_utils')
        _DICT.update(scope, values)
    seen: list[HookCall] = watch_imports(monkeypatch)
    flaky.armed = True
    monkeypatch.setattr(_RecordingKey, 'armed', True)

    result: object = import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )

    flaky.armed = False
    monkeypatch.setattr(_RecordingKey, 'armed', False)
    assert (result, calls) == (None, [])
    stored: dict[typing.Any, object] = dict(_DICT.items(scope))
    assert stored['camel_to_underscore'] is formatters.camel_to_underscore
    relative: list[HookCall] = [call for call in seen if call[1] == 1]
    assert relative[0][2]['marker'] == 'eggs'


def test_import_global_name_without_a_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Import a requested name whose class sets ``__hash__ = None``.

    ``set(modules)`` raised ``TypeError`` for it in 4.2.2 and before
    PR85-R10-IMPORT-01, and so did such a name in ``__all__``. It counts
    by the text that it stores.
    """
    name_class: typing.Any = type('Name', (str,), {'__hash__': None})
    module_name: str = _names_module(
        monkeypatch, {'eggs': 1, '__all__': [name_class('eggs')]}
    )
    scope: dict[str, typing.Any] = {}
    requested: list[typing.Any] = [name_class('sep')]
    import_.import_global('os', requested, locals_={}, globals_=scope)
    import_.import_global(module_name, locals_={}, globals_=scope)
    assert scope == {'sep': os.sep, 'eggs': 1}


@pytest.mark.parametrize('where', ['requested', '__all__'])
def test_import_global_unhashable_name_that_is_no_string(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """Raise ``TypeError`` for an unhashable list name (IMPORT-NONSTR).

    4.2.2 hashed the requested names and the entries of ``__all__`` in
    ``set()``, so a list among them raised ``TypeError``. PR85-R10-IMPORT-01
    skipped it, which the host ruling takes back: only a ``str`` subclass
    counts by its stored text.
    """
    module_name: str = _names_module(
        monkeypatch, {'eggs': 1, '__all__': ['eggs', ['x']]}
    )
    requested: list[typing.Any] | None = None
    if where == 'requested':
        module_name = 'os'
        requested = ['sep', ['x']]
    scope: dict[str, typing.Any] = {}
    with pytest.raises(TypeError, match="unhashable type: 'list'"):
        import_.import_global(
            module_name, requested, locals_={}, globals_=scope
        )
    assert scope == {}


class _OtherHashKey(str):
    """A key whose hash differs from the hash of the text it stores."""

    def __hash__(self) -> int:
        return str.__hash__(self) + 1


@pytest.mark.parametrize('kind', ['dict', 'subclass'])
@pytest.mark.parametrize('reserved', ['__spec__', '__name__'])
def test_import_global_relative_scope_adds_no_import_metadata(
    monkeypatch: pytest.MonkeyPatch, kind: str, reserved: str
) -> None:
    """Give a hook only the metadata that was read (PR85-R11-IMPORT-SCOPE).

    A ``str`` subclass key that stores ``'__spec__'`` under another hash is
    not found by the lookup of the import system, so the package comes
    from ``__package__`` alone. The copy of a subclass scope turned it into
    the plain key ``'__spec__'``, and the hook got a spec that the
    resolution never saw. The import keys of the copy now come from the
    reads of the resolution, never from a key copied to its stored text.
    """
    values: dict[typing.Any, object] = {
        '__name__': 'python_utils.spam',
        '__package__': 'python_utils',
        _OtherHashKey(reserved): 'unrelated',
    }
    scope: dict[typing.Any, object] = (
        values if kind == 'dict' else type('_Scope', (dict,), {})(values)
    )
    seen: list[HookCall] = watch_imports(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )

    relative: list[HookCall] = [call for call in seen if call[1] == 1]
    hook_scope: dict[str, typing.Any] = relative[0][2]
    assert '__spec__' not in hook_scope
    assert hook_scope['__name__'] == 'python_utils.spam'
    assert dict(_DICT.items(scope))['camel_to_underscore'] is (
        formatters.camel_to_underscore
    )


def test_import_global_relative_scope_keeps_a_name_that_is_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hand a hook the ``__name__`` that is found (PR85-R11-IMPORT-SCOPE).

    A ``str`` subclass key with the hash of its text is what a lookup of
    ``'__name__'`` finds, so the hook gets it as the plain key, as the
    import system reads it.
    """
    name_key: typing.Any = type('_PlainKey', (str,), {})('__name__')
    scope: dict[typing.Any, object] = type('_Scope', (dict,), {})(
        {name_key: 'python_utils.spam', '__package__': 'python_utils'}
    )
    seen: list[HookCall] = watch_imports(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )

    relative: list[HookCall] = [call for call in seen if call[1] == 1]
    assert relative[0][2]['__name__'] == 'python_utils.spam'


class _UnorderedName(str):
    """A name whose ordering raises, as ``sorted`` uses it."""

    def __lt__(self, other: object) -> bool:
        raise RuntimeError('ordering of a dir() name')

    def __gt__(self, other: object) -> bool:
        raise RuntimeError('ordering of a dir() name')


@pytest.mark.parametrize(
    ('modules', 'expected'),
    [(['eggs'], {'eggs': 1}), (None, {'eggs': 1, 'spam': 2})],
    ids=['requested', 'all'],
)
def test_import_global_dir_names_are_not_ordered(
    monkeypatch: pytest.MonkeyPatch,
    modules: list[str] | None,
    expected: dict[str, object],
) -> None:
    """Take the names of a ``__dir__`` without running their ordering.

    ``dir()`` sorted what a ``__dir__`` of the module returned before
    ``import_global`` saw the names, so the ``__lt__`` of a ``str``
    subclass among them ran, and its error propagated, as in 4.2.2. Names
    that are all strings are copied to their stored text now, and the
    copies are sorted, so no ordering of a subclass runs
    (PR85-R11-IMPORT-DIR, PR85-R20-IMPORT-ORDER-DOCS). This test replaces
    ``test_import_global_dir_names_are_sorted_as_in_4_2_2``, which pinned
    the sort.
    """
    module_name: str = _names_module(
        monkeypatch,
        {
            'eggs': 1,
            'spam': 2,
            '__dir__': lambda: ['eggs', _UnorderedName('spam')],
        },
    )
    scope: dict[str, typing.Any] = {}
    import_.import_global(module_name, modules, locals_={}, globals_=scope)
    assert scope == expected


#: A program that imports every name of a module of 150 names, once with a
#: ``__dir__`` that lists them out of order, and prints whether both
#: scopes got them in the order of ``set(dir(module))``, as 4.2.2 wrote
#: them.
_DIR_ORDER: str = """
import random, sys, types
from python_utils import import_
names = [f'n{i:03d}' for i in range(150)]
random.Random(1).shuffle(names)
same = []
for listed in (False, True):
    module = types.ModuleType(f'python_utils_order_{listed}')
    for name in names:
        setattr(module, name, name)
    if listed:
        module.__dir__ = lambda: list(names)
    sys.modules[module.__name__] = module
    scope = {}
    import_.import_global(module.__name__, locals_={}, globals_=scope)
    expected = [name for name in set(dir(module)) if name in names]
    same.append([name for name in scope if name in names] == expected)
print(same)
"""


@pytest.mark.parametrize('seed', ['0', '7'])
def test_import_global_writes_the_names_in_the_order_of_4_2_2(
    seed: str,
) -> None:
    """Write the names into the scope in the order of ``set(dir())``.

    4.2.2 wrote every name of a module without ``__all__`` in the order
    of ``set(dir(module))``. ``dir()`` sorts, and a set built from the
    same names in another order iterates them in another order where
    their hashes collide, so the listing sorts the stored text of the
    names as ``dir()`` does (PR85-R11-IMPORT-DIR). The hash seeds are
    ones that showed a different order without the sort, on CPython 3.13.
    """
    import subprocess

    environment: dict[str, str] = {**os.environ, 'PYTHONHASHSEED': seed}
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, '-c', _DIR_ORDER],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == '[True, True]\n'


def test_import_global_dir_without_strings_imports_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip the entries of a ``__dir__`` that are no strings.

    Entries that compare with each other are sorted as ``dir()`` sorts
    them and are then left out, as in the base of the 5.0 branch, so
    nothing is imported and nothing raises (PR85-R11-IMPORT-DIR).
    """
    module_name: str = _names_module(
        monkeypatch, {'eggs': 1, '__dir__': lambda: [2, 1]}
    )
    scope: dict[str, typing.Any] = {}
    import_.import_global(module_name, locals_={}, globals_=scope)
    assert scope == {}


class _Lister:
    """A ``__dir__`` object without a ``__get__``, called without ``self``."""

    def __call__(self) -> list[str]:
        """List one name."""
        return ['eggs', _UnorderedName('spam')]


class _ListedReplacement:
    """An object that ``sys.modules`` holds in place of a module."""

    eggs: int = 1


# Set after the class body, as the type checkers take `__dir__` for a method.
type.__setattr__(_ListedReplacement, '__dir__', _Lister())


def test_import_global_dir_object_without_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call a ``__dir__`` object without a ``__get__`` as ``dir()`` does.

    ``dir()`` calls a special method that has no ``__get__`` as it is,
    without the object, and so does the listing that replaced it
    (PR85-R11-IMPORT-DIR).
    """
    module_name: str = 'python_utils_listed_replacement'
    monkeypatch.setitem(sys.modules, module_name, _ListedReplacement())
    scope: dict[str, typing.Any] = {}
    import_.import_global(module_name, locals_={}, globals_=scope)
    assert scope == {'eggs': 1}


def _listing(*args: object) -> collections.abc.Callable[[], list[str]]:
    """Return a ``__dir__`` that lists ``spam`` and ``eggs``."""
    return lambda: ['spam', 'eggs']


def _class_listing(
    cls: type[typing.Any], *args: object
) -> collections.abc.Callable[[], list[str]]:
    """Return a ``__dir__`` that lists ``spam`` and ``eggs``."""
    return lambda: ['spam', 'eggs']


@pytest.mark.parametrize('modules', [None, ['spam']], ids=['all', 'named'])
@pytest.mark.parametrize('binder', ['staticmethod', 'classmethod'])
def test_import_global_dir_descriptor_with_a_wrapped_get(
    monkeypatch: pytest.MonkeyPatch,
    binder: str,
    modules: list[str] | None,
) -> None:
    """Treat a ``__dir__`` whose ``__get__`` is wrapped as ``dir()`` does.

    ``dir()`` calls the ``__get__`` that the type of the descriptor holds
    as it is, with the descriptor, the object and its type, and does not
    bind it first. A ``staticmethod`` is called that way, and a
    ``classmethod``, which is not callable, raises ``TypeError``, as it
    did in 4.2.2, for the names that are given as well as for the
    discovery of all of them (PR85-R20-IMPORT-DIRECTORY-BINDING).
    """
    getter: object = staticmethod(_listing)
    if binder == 'classmethod':
        getter = classmethod(_class_listing)
    descriptor: type = type('Descriptor', (), {'__get__': getter})
    module_class: type = type(
        'Listed', (ModuleType,), {'__dir__': descriptor()}
    )
    module: ModuleType = module_class('python_utils_wrapped_get')
    vars(module).update(spam=1, eggs=2)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    scope: dict[str, typing.Any] = {}
    if binder == 'classmethod':
        with pytest.raises(TypeError, match="'classmethod' object"):
            dir(module)
        with pytest.raises(TypeError, match="'classmethod' object"):
            import_.import_global(
                module.__name__, modules, locals_={}, globals_=scope
            )
        assert scope == {}
        return

    assert dir(module) == ['eggs', 'spam']
    import_.import_global(module.__name__, modules, locals_={}, globals_=scope)
    assert scope == (
        {'spam': 1, 'eggs': 2} if modules is None else {'spam': 1}
    )


class _IncomparableParent(str):
    """A spec parent whose comparisons raise."""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError('comparison of the spec parent')

    def __ne__(self, other: object) -> bool:
        raise RuntimeError('comparison of the spec parent')

    __hash__ = str.__hash__


@pytest.mark.parametrize(
    ('parent', 'warns'),
    [('python_utils', False), ('python_utils_other', True), (None, True)],
    ids=['same', 'different', 'none'],
)
def test_import_global_spec_parent_is_compared_by_its_text(
    parent: str | None, warns: bool
) -> None:
    """Compare the stored text of the spec parent (PR85-R11-IMPORT-PARENT).

    With ``__package__`` set, the import system compares it with
    ``__spec__.parent``, and for a ``str`` subclass parent it ran the
    ``__eq__`` or ``__ne__`` of that subclass, as in 4.2.2. The import
    system gets the stored text now, so the import works, and a parent
    whose text differs still gets the warning of the running interpreter,
    as a parent that is no string does. This test replaces
    ``test_import_global_spec_parent_is_compared_as_in_4_2_2``, which
    pinned the comparison of the subclass.
    """
    import warnings

    expected: list[tuple[type[Warning], str]] = native_warnings(
        {
            '__package__': 'python_utils',
            '__spec__': FixedSpec(typing.cast(str, parent)),
        }
    )
    assert bool(expected) is warns
    read: object = None if parent is None else _IncomparableParent(parent)
    scope: dict[str, typing.Any] = {
        '__name__': 'python_utils.spam',
        '__package__': 'python_utils',
        '__spec__': SimpleNamespace(parent=read),
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        import_.import_global(
            '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
        )

    assert [
        (warning.category, str(warning.message)) for warning in caught
    ] == expected
    assert scope['camel_to_underscore'] is formatters.camel_to_underscore


@pytest.mark.parametrize('kind', ['plain key', 'subclass key'])
def test_import_global_relative_scope_keeps_a_spec_of_none(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Hand a hook a ``__spec__`` of ``None`` (PR85-R12-IMPORT-SPEC-NONE).

    A ``str`` subclass key with the hash of its text is what a lookup of
    ``'__spec__'`` finds, and in 4.2.2 a hook read ``None`` from it. The
    copy left the key out and put a spec back only when it was not
    ``None``, so the hook got a ``KeyError``. A spec that is missing stays
    missing.
    """
    key: str = (
        '__spec__'
        if kind == 'plain key'
        else type('_PlainKey', (str,), {})('__spec__')
    )
    scope: dict[typing.Any, object] = type('_Scope', (dict,), {})(
        {'__name__': 'python_utils.spam', '__package__': 'python_utils'}
    )
    _DICT.__setitem__(scope, key, None)
    seen: list[HookCall] = watch_imports(monkeypatch)
    import_.import_global(
        '.formatters', ['camel_to_underscore'], locals_={}, globals_=scope
    )

    relative: list[HookCall] = [call for call in seen if call[1] == 1]
    hook_scope: dict[str, typing.Any] = relative[0][2]
    assert '__spec__' in hook_scope
    assert hook_scope['__spec__'] is None


@pytest.mark.parametrize('modules', [['eggs'], None], ids=['requested', 'all'])
def test_import_global_namespace_with_other_keys_goes_through_dir(
    monkeypatch: pytest.MonkeyPatch,
    modules: list[str] | None,
) -> None:
    """Let ``dir()`` sort mixed keys (PR85-R12-IMPORT-DIR-FASTPATH).

    The namespace of a plain module was taken without ``dir()``, so a key
    that is no ``str`` was never compared, and the requested names were
    copied where 4.2.2 raised from the sort of ``dir()`` before it wrote
    anything. The shortcut now holds only for a namespace whose keys are
    all plain ``str``, and a listing with an entry that is no string is
    sorted as ``dir()`` sorts it. The case of a ``str`` subclass key, which
    raised from its ordering here, moved to
    ``test_import_global_namespace_with_a_str_subclass_key`` with
    PR85-R11-IMPORT-DIR.
    """
    module_name: str = _names_module(monkeypatch, {'eggs': 1})
    _DICT.__setitem__(sys.modules[module_name].__dict__, 5, None)
    scope: dict[str, typing.Any] = {}
    with pytest.raises(TypeError):
        import_.import_global(module_name, modules, locals_={}, globals_=scope)
    assert scope == {}


@pytest.mark.parametrize(
    ('modules', 'expected'),
    [(['eggs'], {'eggs': 1}), (None, {'eggs': 1, 'spam': None})],
    ids=['requested', 'all'],
)
def test_import_global_namespace_with_a_str_subclass_key(
    monkeypatch: pytest.MonkeyPatch,
    modules: list[str] | None,
    expected: dict[str, object],
) -> None:
    """List a ``str`` subclass key without ordering it (PR85-R11-IMPORT-DIR).

    The namespace goes through the listing of ``dir()``, which sorts the
    stored text of names that are all strings, so the ``__lt__`` of the
    key does not run (PR85-R20-IMPORT-ORDER-DOCS).
    """
    module_name: str = _names_module(monkeypatch, {'eggs': 1})
    _DICT.__setitem__(
        sys.modules[module_name].__dict__, _UnorderedName('spam'), None
    )
    scope: dict[str, typing.Any] = {}
    import_.import_global(module_name, modules, locals_={}, globals_=scope)
    assert scope == expected
