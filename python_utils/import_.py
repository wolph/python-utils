"""
This module provides utilities for importing modules and handling exceptions.

Classes:
    DummyError(Exception):
        A custom exception class used as a default for exception handling.

Functions:
    import_global(name, modules=None, exceptions=DummyError, locals_=None,
        globals_=None, level=-1):
        Imports the requested items into the global scope, with support for
        relative imports and custom exception handling.
"""

import collections.abc
import functools
import importlib
import itertools
import operator
import sys
import types
import typing

from python_utils import _aliases
from python_utils._shown import shown, type_name


class DummyError(Exception):
    """A custom exception class used as a default for exception handling."""


#: Backwards-compatible legacy alias for ``DummyError``.
DummyException = DummyError

#: ``dict`` itself, whose methods read the scope of a relative import
#: unbound, so that a ``dict`` subclass runs none of its own, as in
#: ``__import__`` (PR4-R9-12). It is typed loosely, because the unbound
#: methods of the generic ``dict`` have no type arguments.
_DICT: typing.Any = dict
#: What ``_package`` returns for a scope without a ``__spec__`` key, apart
#: from one whose ``__spec__`` is ``None`` (PR85-R12-IMPORT-SPEC-NONE).
_MISSING: typing.Final[object] = object()


def _get_attribute(
    module: typing.Any,
    attr: str,
    name: str,
    traversed: collections.abc.Callable[[], str],
) -> typing.Any:
    """Return ``module.attr``, importing it as a submodule when needed.

    A submodule only becomes an attribute of its parent once something has
    imported it. Only a module has submodules, which the type of
    ``module`` decides, or ``sys.modules`` holding ``module`` under the
    name that led to it, as for the final target of ``import_global``. A
    module is asked for its ``__name__``, as it always was, and a
    replacement that ``sys.modules`` holds is known by the name that led
    to it.

    Args:
        module: The module, or other object, to take the attribute from.
        attr: The name of the attribute or submodule.
        name: The full dotted name that is being imported, for the error.
        traversed: Returns the absolute name that led to ``module``. It is
            only called for an object that is not a module.

    Returns:
        The attribute or the imported submodule.

    Raises:
        ImportError: When ``module`` has no such attribute or submodule. An
            error that the submodule raises while it is imported is passed
            on as it is, a missing dependency included.
    """
    try:
        return getattr(module, attr)
    except AttributeError as error:
        # The type decides, because `isinstance` honours the `__class__`
        # that an object reports, which a `Mock` of a module sets.
        parent: str | None
        if issubclass(type(module), types.ModuleType):
            parent = _module_name(module)
        else:
            parent = traversed()
            if not _is_registered(module, parent):
                parent = None
        if parent is None:
            # The same error as for a missing module, as it always was.
            raise ImportError(f'No module named {name}') from error

    submodule: str = f'{parent}.{attr}'
    try:
        return importlib.import_module(submodule)
    except ModuleNotFoundError as error:
        missing: str = _missing_name(error)
        if missing != submodule and not submodule.startswith(f'{missing}.'):
            # The submodule exists and one of its own imports is missing.
            raise

        raise ImportError(f'No module named {name}') from error


def _module_name(module: typing.Any) -> str | None:
    """Return the ``__name__`` of ``module`` as the text it stores.

    The name is read as it always was, and a ``str`` subclass counts by its
    stored text, so its ``__format__`` and ``__str__`` do not run when the
    name of a submodule is put together (PR85-R13-IMPORT-PARENT-FORMAT).

    Args:
        module: A module, possibly detached from ``sys.modules``, whose
            ``__name__`` can be any object.

    Returns:
        The name as a plain ``str``, or ``None`` when it is no string and
        so names no package with submodules.
    """
    found: object = module.__name__
    if not issubclass(type(found), str):
        return None

    return str.__add__(typing.cast(str, found), '')


def _missing_name(error: ImportError) -> str:
    """Return the name of the module that ``error`` reports as missing.

    The name is read through the descriptor of ``ImportError`` itself, so
    an error of an import hook cannot answer with a property of its own.

    Args:
        error: The error of the import.

    Returns:
        The name as a plain ``str``, empty when the error has none.
    """
    name: object = ImportError.__dict__['name'].__get__(error)
    if not issubclass(type(name), str):
        return ''

    return str.__add__(typing.cast(str, name), '')


def _import_error_text(error: ImportError) -> str:
    """Return the message of ``error`` without running code of its class.

    The message of an error that the import system raises is its ``msg``.
    It is read through the descriptor of ``ImportError``, so the
    ``__str__`` of an error class of an import hook does not run. An
    error without a text message is shown by its type.

    Args:
        error: The error of the import.

    Returns:
        The message.
    """
    message: object = ImportError.__dict__['msg'].__get__(error)
    if issubclass(type(message), str):
        return str.__add__(typing.cast(str, message), '')

    return shown(error)


def _package(
    globals_: dict[str, typing.Any],
) -> tuple[str, object, object]:
    """Return the package that a relative import in ``globals_`` starts from.

    This is the rule of the import system, with the reads that it makes:
    ``__package__`` when it is set, then the parent of ``__spec__``, and
    otherwise ``__name__``, which names the package itself when the scope
    has a ``__path__``. With ``__package__`` and ``__spec__`` both set, the
    parent of the spec is read as well, which the import system compares
    with ``__package__``. The package is read once, before the import, and
    both the import and the lookup in ``sys.modules`` use the result, so a
    ``__spec__.parent`` that changes or fails on a second read cannot make
    them disagree.

    Args:
        globals_: The global scope of the relative import.

    Returns:
        The dotted name of the package, which is empty for a scope at the
        top level, which the import rejects. Next to it the parent of
        ``__spec__`` as it was read, and the package when the spec was not
        read, and the ``__spec__`` that was read, which may be ``None``,
        or ``_MISSING`` when the scope has no such key.

    Raises:
        TypeError: When the name that is found is not a string.
    """
    import warnings

    # The methods of `dict` read the scope, as `__import__` does, so none
    # of a `dict` subclass runs (PR4-R9-12).
    package: object = _DICT.get(globals_, '__package__')
    found: object = _DICT.get(globals_, '__spec__', _MISSING)
    spec: typing.Any = None if found is _MISSING else found
    # The type decides, and a `str` subclass counts by its stored text, so
    # no method of it runs (PR4-R9-5).
    if package is not None:
        if not issubclass(type(package), str):
            raise TypeError('package must be a string')

        text: str = str.__add__(typing.cast(str, package), '')
        # The import system compares the two and warns, with the category
        # and the message of the running interpreter. A parent of a `str`
        # subclass is handed over as its stored text, so that comparison
        # runs no `__eq__` or `__ne__` of the subclass
        # (PR85-R11-IMPORT-PARENT).
        read: object = text if spec is None else spec.parent
        if issubclass(type(read), str):
            read = str.__add__(typing.cast(str, read), '')
        return text, read, found

    if spec is not None:
        parent: object = spec.parent
        if not issubclass(type(parent), str):
            raise TypeError('__spec__.parent must be a string')

        text = str.__add__(typing.cast(str, parent), '')
        return text, text, found

    # The warning of the import system, from the frame of `import_global`,
    # which called `__import__` and got this warning from it in 4.2.2.
    warnings.warn(
        "can't resolve package from __spec__ or __package__, falling back on "
        '__name__ and __path__',
        ImportWarning,
        stacklevel=2,
    )
    name: object = _DICT.__getitem__(globals_, '__name__')
    if not issubclass(type(name), str):
        raise TypeError('__name__ must be a string')

    text = str.__add__(typing.cast(str, name), '')
    package = (
        text
        if _DICT.__contains__(globals_, '__path__')
        else text.rpartition('.')[0]
    )
    return package, package, found


class _SpecView:
    """The module spec of a relative import, as ``__import__`` gets it.

    ``parent`` is the parent of the spec as it was read once, and every
    other attribute, such as ``origin``, ``loader`` and ``name``, is read
    from the spec of the caller. With ``__package__`` set, the import
    system reads ``__spec__.parent`` once more to compare the two, and a
    parent that changed or failed on that read would make the import
    disagree with the lookup in ``sys.modules``. The import system still
    finds a difference that was there, and warns about it as it does for
    the scope itself. ``parent`` is the stored text of a ``str`` or
    ``str`` subclass parent, so the import system compares it without the
    ``__eq__`` or ``__ne__`` of the subclass, which 4.2.2 ran
    (PR85-R11-IMPORT-PARENT). Any other parent is the object that was
    read. The view is not the spec itself, so an identity,
    ``isinstance`` or equality check against the real spec does not hold
    for it.
    """

    __slots__ = ('__parent', '__spec')

    def __init__(self, spec: object, parent: object) -> None:
        """Wrap ``spec`` with ``parent`` as its parent.

        Args:
            spec: The ``__spec__`` of the importing scope, not ``None``.
            parent: The parent of the spec as it was read once.
        """
        self.__spec: object = spec
        self.__parent: object = parent

    @property
    def parent(self) -> object:
        """Return the parent of the spec as it was read once."""
        return self.__parent

    def __getattr__(self, name: str) -> typing.Any:
        """Return the attribute ``name`` of the spec of the caller.

        Args:
            name: The name of an attribute that the view does not have.

        Returns:
            The attribute of the spec.

        Raises:
            AttributeError: When the spec has no such attribute.
        """
        # Read directly, so a view without its slots cannot recurse here.
        spec: object = object.__getattribute__(self, '_SpecView__spec')
        return getattr(spec, name)


#: The names that the import system reads from the scope of a relative
#: import.
_IMPORT_KEYS: tuple[str, ...] = (
    '__package__',
    '__spec__',
    '__name__',
    '__path__',
)


def _relative_scope(
    globals_: dict[str, typing.Any],
    package: str,
    parent: object,
    spec: object,
) -> dict[str, typing.Any]:
    """Return the scope that ``__import__`` gets for a relative import.

    It is a copy of ``globals_``, so an import hook that reads
    ``__name__`` or any other name of the importing module finds it, with
    ``__package__`` set to the package that was resolved once. The import
    reads the package from there, and the lookup in ``sys.modules`` uses
    the same answer. A ``__spec__`` other than ``None`` is a ``_SpecView``
    in the copy, whose ``parent`` is the one that was read once and whose
    other attributes are those of the spec. A ``__spec__`` of ``None`` that
    was found stays ``None`` (PR85-R12-IMPORT-SPEC-NONE). The spec is the
    one that the resolution of the package read, and a ``__name__`` or
    ``__path__`` is the one that a lookup in the scope finds, never a key
    that only becomes one of those names when it is copied to its stored
    text (PR85-R11-IMPORT-SCOPE).

    Args:
        globals_: The global scope of the relative import.
        package: The package that the import starts from.
        parent: The parent of ``__spec__`` as it was read once.
        spec: The ``__spec__`` that was read, or ``_MISSING``.

    Returns:
        A new dict for the ``globals`` argument of ``__import__``.
    """
    scope: dict[str, typing.Any] = _scope_copy(globals_)
    for key in ('__name__', '__path__'):
        if key not in scope and _DICT.__contains__(globals_, key):
            scope[key] = _DICT.__getitem__(globals_, key)
    scope['__package__'] = package
    if spec is not _MISSING:
        scope['__spec__'] = None if spec is None else _SpecView(spec, parent)

    return scope


def _scope_copy(globals_: dict[str, typing.Any]) -> dict[str, typing.Any]:
    """Return a copy of a scope that hashes none of its keys again.

    A key of the scope that has nothing to do with the import, and whose
    hash fails once it is stored, cannot make the import fail, as it did
    not in 4.2.2, which passed the scope itself to ``__import__``
    (PR85-R10-IMPORT-02). A ``dict`` is copied by ``dict.copy``, which
    takes the hashes that it stores. ``dict.copy`` and ``dict()`` call the
    ``keys`` and ``__getitem__`` of a subclass with an ``__iter__`` of its
    own, so a subclass is read from its storage by the items view of
    ``dict`` instead (PR4-R9-12). Every string key of it goes in as the
    text that it stores, which ``str`` hashes itself, and a key that is no
    string, which no import hook looks up by name, is left out. So is a
    ``str`` subclass key whose text is one of the names that the import
    system reads, which ``_relative_scope`` takes from the reads of the
    resolution instead (PR85-R11-IMPORT-SCOPE).

    Args:
        globals_: The global scope of the relative import.

    Returns:
        A new ``dict``.
    """
    if type(globals_) is dict:
        return globals_.copy()

    scope: dict[str, typing.Any] = {}
    for key, value in _DICT.items(globals_):
        if type(key) is str:
            scope[key] = value
        elif issubclass(type(key), str):
            text: str = str.__add__(key, '')
            if text not in _IMPORT_KEYS:
                scope[text] = value

    return scope


def _absolute_name(name_parts: list[str], level: int, package: str) -> str:
    """Return the name that ``sys.modules`` has for an imported target.

    Args:
        name_parts: The parts of the dotted name, without leading dots.
        level: The number of parent packages to go up, 0 or lower for an
            absolute import.
        package: The package that a relative import started from.

    Returns:
        The absolute dotted name of the target.
    """
    name: str = '.'.join(name_parts)
    if level <= 0:
        return name

    # One level is the package itself, every further one drops a part.
    base: str = package.rsplit('.', level - 1)[0]
    return f'{base}.{name}'


def _is_registered(candidate: object, name: str) -> bool:
    """Return whether ``sys.modules`` holds ``candidate`` as ``name``.

    A module may replace itself in ``sys.modules`` with an object of
    another type, which is then the module of that name. The same object
    under another name is an ordinary attribute.

    Args:
        candidate: The object that a dotted name led to, not a module.
        name: The absolute dotted name that led to it.

    Returns:
        ``True`` for the object of a module that replaced itself.
    """
    # A `None` in `sys.modules` blocks an import, it is not a module.
    return candidate is not None and sys.modules.get(name) is candidate


#: The highest ``level`` that ``__import__`` takes, the maximum of a C int.
_MAX_LEVEL: int = 2**31 - 1


def _check_level_limit(level: int) -> None:
    """Reject a ``level`` that does not fit a C int.

    Args:
        level: The number of parent packages to go up, possibly an ``int``
            subclass, which is compared through ``int`` itself.

    Raises:
        ValueError: When ``level`` is above ``2**31 - 1``, for which Python
            raises ``OverflowError``.
    """
    if int.__gt__(level, _MAX_LEVEL):
        raise ValueError(
            f'level must be at most {_MAX_LEVEL}, got {shown(level)}'
        )


def _check_level(level: int, globals_: object) -> None:
    """Reject a ``level`` that ``__import__`` answers with an unrelated error.

    Args:
        level: The number of parent packages to go up, 0 or lower for an
            absolute import.
        globals_: The global scope that a relative import starts from.

    Raises:
        ValueError: When ``level`` does not fit a C int, for which Python
            raises ``OverflowError``.
        TypeError: When ``level`` asks for a relative import and
            ``globals_`` is no ``dict``, with the message of ``__import__``
            (PR4-R9-10).
        ImportError: When ``level`` asks for a relative import and
            ``globals_`` names no package, spec or module to start from, for
            which Python raises ``KeyError``.
    """
    _check_level_limit(level)
    # `__import__` takes the scope of a relative import only as a dict,
    # and its type decides, as for the other values (PR4-R9-10).
    if level <= 0:
        return
    if not issubclass(type(globals_), dict):
        raise TypeError('globals must be a dict')

    # A string, because subscripting `dict` at run time imports a helper on
    # PyPy, which an import hook would see as a call.
    scope: dict[str, typing.Any] = typing.cast(
        'dict[str, typing.Any]', globals_
    )
    if (
        _DICT.get(scope, '__package__') is None
        and _DICT.get(scope, '__spec__') is None
        and not _DICT.__contains__(scope, '__name__')
    ):
        raise ImportError(
            'attempted relative import with no known parent package'
        )


def _listed_names(module: object) -> set[str]:
    """Return the names that ``dir(module)`` lists, as a set.

    ``dir()`` of a plain module without a ``__dir__`` of its own lists the
    keys of its namespace, which are taken as they are when every key is a
    plain ``str``, without the sorted list that ``dir()`` makes first. That
    list cost most of the time of an ``import_global`` call. Every other
    object, and a namespace with any other key, is listed as ``dir()``
    lists it, sorted by the stored text when every name is a string, so no
    ordering of a ``str`` subclass runs (PR85-R11-IMPORT-DIR,
    PR85-R12-IMPORT-DIR-FASTPATH).

    Args:
        module: The module, or other object, that is imported from.

    Returns:
        The names.
    """
    if type(module) is types.ModuleType:
        namespace: dict[str, object] = module.__dict__
        # The types first, so the lookup of `__dir__` compares no key of
        # another type.
        if _all_plain(namespace) and '__dir__' not in namespace:
            return set(namespace)

    names, plain = _directory(module)
    # Only membership counts here, so plain strings need no sort.
    return (
        typing.cast('set[str]', set(names)) if plain else _exact_names(names)
    )


def _directory(module: object) -> tuple[list[typing.Any], bool]:
    """Return what ``dir(module)`` lists, sorted where the sort runs code.

    ``dir()`` calls the ``__dir__`` of the type of ``module``, found as a
    special method, and sorts the result. A list of plain ``str`` is
    returned unsorted, since sorting it runs no code and only the order in
    which the names go into a set depends on it, so a caller that needs
    that order sorts it, and one that does not saves the time. When every
    entry is a ``str`` or a ``str`` subclass, each is copied to its stored
    text and the copies are sorted, so the ordering of a subclass does not
    run (PR85-R11-IMPORT-DIR). A list with any other entry is sorted as
    ``dir()`` sorts it, so it raises where 4.2.2 raised, such as the
    ``TypeError`` for an ``int`` among the names
    (PR85-R12-IMPORT-DIR-FASTPATH).

    Args:
        module: The module, or other object, that is imported from.

    Returns:
        The names, and whether they are all plain ``str``.
    """
    kind: type = type(module)
    listed: collections.abc.Iterable[object]
    if kind is types.ModuleType:
        # The type is built in, so its `__dir__` is the one `dir()` finds.
        listed = types.ModuleType.__dir__(
            typing.cast(types.ModuleType, module)
        )
    else:
        # Every class inherits the `__dir__` of `object`.
        found: object = _type_attribute(kind, '__dir__')
        binder: typing.Any = _type_attribute(type(found), '__get__')
        listing: typing.Any = (
            found if binder is None else binder(found, module, kind)
        )
        listed = listing()

    # `Any`, as a list that is not all strings is sorted as it comes.
    names: list[typing.Any] = list(listed)
    if _all_plain(names):
        return names, True

    # The types decide, read in C, which costs little next to the sort.
    if all(map(issubclass, map(type, names), itertools.repeat(str))):
        copies: list[typing.Any] = sorted(
            map(
                str.__add__,
                typing.cast(list[str], names),
                itertools.repeat(''),
            )
        )
        return copies, True

    return sorted(names), False


def _directory_names(names: list[typing.Any], plain: bool) -> set[str]:
    """Return what ``_directory`` listed as a set in the order of ``dir()``.

    Plain strings are sorted first, so the set iterates them, and
    ``import_global`` writes them into the scope, in the order of 4.2.2,
    which built the set from the sorted list of ``dir()``.

    Args:
        names: The names that ``_directory`` returned.
        plain: Whether they are all plain ``str``.

    Returns:
        The names as plain ``str``.
    """
    if not plain:
        return _exact_names(names)

    # Plain strings sort without any code of the caller.
    names.sort()
    # A string, because subscribing `set` at run time imports a module on
    # PyPy, through an import hook of the caller.
    return typing.cast('set[str]', set(names))


def _type_attribute(kind: type, name: str) -> object | None:
    """Return the attribute ``name`` of ``kind`` as a special method lookup.

    The namespaces along the method resolution order are read through the
    descriptors of ``type``, so no ``__getattribute__`` of a metaclass
    runs, and nothing is bound.

    Args:
        kind: The class.
        name: The name of the attribute.

    Returns:
        The attribute, or ``None`` when no class in the order defines it.
    """
    for owner in type.__dict__['__mro__'].__get__(kind):
        namespace: collections.abc.Mapping[str, object] = type.__dict__[
            '__dict__'
        ].__get__(owner)
        if name in namespace:
            return namespace[name]

    return None


def _all_plain(names: collections.abc.Iterable[object]) -> bool:
    """Return whether every one of ``names`` is a plain ``str``.

    The types are compared by identity, so no code of a name or of its
    metaclass runs.

    Args:
        names: The names, a ``dict`` or a ``list``, which can be read
            again.

    Returns:
        Whether every name is of the exact type ``str``.
    """
    return all(map(operator.is_, map(type, names), itertools.repeat(str)))


def _exact_names(names: collections.abc.Iterable[object]) -> set[str]:
    """Return the strings among ``names`` as plain ``str``, in a set.

    A ``str`` subclass is copied to its stored text before this function
    hashes or compares it, so its own ``__hash__`` and ``__eq__`` do not
    run here and a subclass without a hash counts like any other name
    (PR85-R10-IMPORT-01). What ``dir()`` lists comes from ``_directory``,
    which sorts a list of strings by their stored text, so the ordering of
    such a name does not run either (PR85-R11-IMPORT-DIR).
    Anything that is no string is hashed and left out, as ``set()`` hashed
    it in 4.2.2, so one without a hash, such as a list, raises
    ``TypeError`` as it did there (IMPORT-NONSTR). When every
    name is a plain ``str``, which is the usual case, the names go into the
    set as they are. The types are compared by identity, so the check runs
    no code of a metaclass either.

    Args:
        names: The names. A ``dict``, such as the namespace of a module, or
            a ``list`` is read twice, which runs no code of the caller, so
            ``set`` can reuse the hashes that a ``dict`` stores. Anything
            else is iterated once.

    Returns:
        The names as plain ``str``.
    """
    items: collections.abc.Iterable[object] = names
    if type(names) is not dict and type(names) is not list:
        items = list(names)
    if _all_plain(items):
        # A string, because subscribing `set` at run time imports a
        # module on PyPy, through an import hook of the caller.
        return typing.cast('set[str]', set(items))

    exact: set[str] = set()
    for item in items:
        if type(item) is str:
            exact.add(item)
        elif issubclass(type(item), str):
            exact.add(str.__add__(typing.cast(str, item), ''))
        else:
            hash(item)

    return exact


def import_global(  # noqa: C901
    name: str,
    modules: list[str] | None = None,
    exceptions: _aliases.ExceptionsType = DummyError,
    locals_: _aliases.OptionalScope = None,
    globals_: _aliases.OptionalScope = None,
    level: int = -1,
) -> typing.Any:  # sourcery skip: hoist-if-from-if
    """Import the requested items into the global scope.

    WARNING! this method _will_ overwrite your global scope
    If you have a variable named `path` and you call `import_global('sys')`
    it will be overwritten with `sys.path`

    Args:
        name (str): the name of the module to import, e.g. sys. A dotted
            name has to end at a module: ``collections.OrderedDict`` names
            a class and raises ``ImportError``.
        modules (list[str]): the names to import from the module, use None
            for everything. An empty list also imports everything. A single
            name needs a list as well, a bare string is read as a collection
            of one-character names. Names that start with an underscore are
            never imported. Declared or explicitly requested names may be
            provided lazily by the module, even if absent from ``dir()``.
            A requested name that the module does not export is skipped
            without an error, also one that ``dir()`` lists but the module
            does not have, so check the scope afterwards when the name is
            required. An error of writing a name to the scope is passed
            on, also for a name that the module exports lazily, which
            4.2.2 skipped without an error when the write failed.
        exceptions (Exception): the exception to catch, e.g. ImportError
        locals_: the `locals()` method (in case you need a different scope)
        globals_: the `globals()` method (in case you need a different scope)
        level (int): the level to import from, this can be used for
            relative imports. An ``int`` subclass counts by the number it
            stores, none of its methods is called. The same goes for the
            text of a ``str`` subclass in ``name``, in ``modules`` and in
            the package names of the scope, and a ``dict`` subclass scope
            is read with the methods of ``dict``. The import system
            compares ``__package__`` with the stored text of a
            ``__spec__.parent`` of a ``str`` subclass, so the comparison of
            that subclass does not run. The names that ``dir()``
            lists are sorted by their stored text when they are all
            strings, so their own ordering does not run.

    Raises:
        TypeError: When ``name`` is not a string. This error is raised
            before anything else and ``exceptions`` does not catch it. Also
            when ``level`` is not an ``int`` and ``name`` has no leading
            dots to replace it, whatever the number and the scope are.
            The types are those of the real class, and the message shows
            the value without running any code of it.
        ValueError: When ``level`` is above ``2**31 - 1``, also when
            ``name`` has leading dots that replace the level.
        ImportError: When the module cannot be imported, which includes a
            relative ``name`` in a scope that names no package, spec or
            module to start from, and a ``name`` that leads to an object
            that is not a module.
    """
    # The annotation is a promise of the caller, the check is for the rest.
    # The type of the value decides, not the `__class__` that it reports,
    # which `isinstance` would ask the value for.
    # `Any` instead of a cast, which would cost a call on every use.
    candidate: typing.Any = name
    if not issubclass(type(candidate), str):
        raise TypeError(
            f'name must be a str, got {type_name(candidate)}: '
            f'{shown(candidate)}'
        )

    # The stored text, so no method of a `str` subclass decides what is
    # imported (PR4-R9-5). `str.__add__` copies it on PyPy too, where
    # `str.__str__` of a subclass gives a `str` whose length is the one
    # that the `__len__` of the subclass reports.
    name = str.__add__(candidate, '')
    frame = None
    name_parts: list[str] = name.split('.')
    modules_set: set[str] = set()
    try:
        # If locals_ or globals_ are not given, autodetect them by inspecting
        # the current stack
        if locals_ is None or globals_ is None:
            import inspect

            frame = inspect.stack()[1][0]

            if locals_ is None:
                locals_ = frame.f_locals

            if globals_ is None:
                globals_ = frame.f_globals

        try:
            # The level of the caller is checked before the leading dots of
            # a relative name replace it. Only an int can be compared here:
            # a level of another type under a relative name was never used,
            # and under an absolute name it is rejected below.
            supplied_level: typing.Any = level
            if issubclass(type(supplied_level), int):
                # The limit is checked on the stored number before it is
                # copied, so a huge level is refused without a copy of it
                # (PR4-R9-ERROR-06). Then one plain copy, so no comparison
                # of an `int` subclass runs. `int.__add__` reads the number
                # on PyPy too, where `int.__int__` calls the subclass.
                _check_level_limit(supplied_level)
                level = int.__add__(supplied_level, 0)

            # Relative imports are supported (from .spam import eggs). Each
            # leading dot counts as one level, so ``..spam`` goes up two.
            # An empty or dots-only name keeps the one-level path it had in
            # 4.2.0, and with it the IndexError or ModuleNotFoundError.
            multi_dot: bool = False
            if not name_parts[0]:
                remainder: str = name.lstrip('.')
                dots: int = len(name) - len(remainder)
                if dots > 1 and remainder:
                    multi_dot = True
                    level = dots
                    name_parts = remainder.split('.')
                else:
                    name_parts = name_parts[1:]
                    level = 1

            # The type comes before the value: a float is not a level,
            # however large it is and whatever scope the call has.
            effective_level: typing.Any = level
            if not issubclass(type(effective_level), int):
                raise TypeError(
                    'level must be an int, got '
                    f'{type_name(effective_level)}: '
                    f'{shown(effective_level)}'
                )

            package: str = ''
            try:
                _check_level(level, globals_)
                scope: dict[str, typing.Any] = globals_
                if level > 0:
                    package, parent, spec = _package(globals_)
                    scope = _relative_scope(globals_, package, parent, spec)

                module = __import__(
                    name=name_parts[0] or '.',
                    globals=scope,
                    locals=locals_,
                    fromlist=name_parts[1:],
                    level=max(level, 0),
                )

                # Make sure we get the right part of a dotted import (i.e.
                # spam.eggs should return eggs, not spam)
                for index, attr in enumerate(name_parts[1:], start=1):
                    module = _get_attribute(
                        module,
                        attr,
                        '.'.join(name_parts),
                        functools.partial(
                            _absolute_name, name_parts[:index], level, package
                        ),
                    )
            except ImportError as error:
                # Every multi-dot name failed with ModuleNotFoundError in
                # 4.2.0. Python raises a plain ImportError for some of them,
                # such as going above the top-level package, which
                # `except ModuleNotFoundError` misses. The subclass is
                # caught by both. The type of the error decides, as it does
                # for `except`, not the `__class__` that it reports
                # (PR4-R9-9).
                if not multi_dot or issubclass(
                    type(error), ModuleNotFoundError
                ):
                    raise
                raise ModuleNotFoundError(
                    _import_error_text(error), name=name
                ) from error

            # A dotted name can end at a class, a function or a constant.
            # Importing "everything" from one of those would copy its
            # methods into the scope, or nothing at all. The type decides,
            # because `isinstance` honours the `__class__` that an object
            # reports, which a `Mock` of a module sets to the module type.
            if not issubclass(
                type(module), types.ModuleType
            ) and not _is_registered(
                module, _absolute_name(name_parts, level, package)
            ):
                raise ImportError(f'{name} is not a module')

            # If no list of modules is given, autodetect from either __all__
            # or a dir() of the module
            if not modules:
                # `dir()` first, as 4.2.2 called it for the default of
                # `getattr` before it looked `__all__` up.
                directory: list[typing.Any]
                plain: bool
                directory, plain = _directory(module)
                declared: object = getattr(module, '__all__', _MISSING)
                modules_set = (
                    _directory_names(directory, plain)
                    if declared is _MISSING
                    else _exact_names(
                        typing.cast(collections.abc.Iterable[object], declared)
                    )
                )
            else:
                modules_set = _exact_names(modules)

            # Add all items in modules to the global scope. A name that dir()
            # does not list can still be a lazy export of the module's
            # __getattr__. It is resolved only when __all__ declares it, and
            # skipped when that fails, as it was before lazy exports. A name
            # that dir() lists but the module does not have is skipped like
            # any other name that it does not export (PR4-R8-04).
            listed: set[str] = _listed_names(module)
            exported: set[str] = _exact_names(getattr(module, '__all__', ()))
            # The names are plain `str` by now: the type decided, not the
            # `__class__` that `isinstance` would ask for, and the stored
            # text of a subclass was taken (PR4-R9-5, PR85-R10-IMPORT-01).
            for k in modules_set:
                if not k or k[0] == '_':
                    continue
                # Only the lookup is guarded, so an error of the write to the
                # scope propagates (PR85-R9-IMPORT-WRITE). 4.2.2 did so for
                # a listed name only and skipped a lazy export whose write
                # failed (PR85-R15-LAZY-WRITE-CHANGELOG).
                value: object
                if k in listed:
                    try:
                        value = getattr(module, k)
                    except AttributeError:
                        continue
                elif k in exported:
                    try:
                        value = getattr(module, k)
                    except Exception:
                        # A failing lazy export was never imported before.
                        continue
                else:
                    continue

                globals_[k] = value
        except exceptions as e:
            return e
    finally:
        # Clean up, just to be sure
        del (  # pyrefly: ignore[unsupported-delete]
            name,
            name_parts,
            modules,
            modules_set,
            exceptions,
            locals_,
            globals_,
            frame,
        )
    return None
