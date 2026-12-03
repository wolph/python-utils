"""The default ``logger`` of ``Logged`` and ``Logurud``, created on first use.

This module is private. ``python_utils.logger`` and ``python_utils.loguru``
put ``DefaultLogger`` after ``LoggerBase`` among the bases of their classes,
so the default lookup lives on a class of its own: a ``logger`` that is
assigned to ``Logged`` or ``Logurud`` itself, or to any subclass, is found
first, and deleting it uncovers the default again. The lookup gives way to
a ``logger`` of a class after it as well, such as a mixin.
"""

from __future__ import annotations

import abc
import collections.abc
import itertools
import types
import typing

__all__ = ['ClassLogger', 'DefaultLogger', 'backend', 'marker']

#: Name of the class attribute that caches the default logger of a class,
#: with the class that it belongs to.
LOGGER_CACHE: str = '_python_utils_logger'
#: Name of the class attribute that caches the namespaces of the classes
#: after the holder of the lookup, with the method resolution order that
#: they were taken from. The namespaces are live views, so a ``logger``
#: that is assigned to such a class later is still seen.
LATER_CACHE: str = '_python_utils_logger_later'
#: Name of the class attribute that holds the ``Marker`` of a class.
BACKEND: str = '_python_utils_backend'
#: Name of the class attribute that holds the methods that ``_resolve``
#: assigned to a class, by name. A class that finds such a copy in a base
#: looks past it to the class that defines the method
#: (PR85-R15-INHERITED-DISPATCH).
COPIES: str = '_python_utils_copies'

#: What ``LATER_CACHE`` holds: a method resolution order and the namespaces
#: of the classes after the holder of the lookup in it.
_Later = tuple[
    tuple[type, ...] | None,
    tuple[collections.abc.Mapping[str, object], ...],
]
#: What ``LOGGER_CACHE`` holds: the class that the logger was created for
#: and the logger.
_Cached = tuple[type | None, typing.Any]
#: The cache entries that belong to no class: no method resolution order
#: with no namespaces, and no class with no logger.
_NO_LATER: _Later = (None, ())
_NO_LOGGER: _Cached = (None, None)
#: The namespace of a class, read through the descriptor of ``type``, so
#: that the ``__getattribute__`` of a metaclass does not see the read and
#: cannot refuse it, as it can for ``vars`` (PR85-R17-CLASS-NAMESPACE-HOOK).
_namespace: collections.abc.Callable[
    [type], collections.abc.Mapping[str, typing.Any]
] = type.__dict__['__dict__'].__get__
#: What ``BACKEND`` holds: the method resolution order that a class was
#: resolved for, the logging mixin that comes last in it, ``Logged`` or
#: ``Logurud``, whose logger and methods the class uses, and the live
#: namespaces of the classes between that mixin and its own next base,
#: whose overrides come before the methods of that base. A subclass
#: inherits the attribute and a class whose bases change gets a new
#: order, so the order in it tells whether the class was resolved
#: itself, as it is now.
Marker = tuple[
    tuple[type, ...], type, tuple[collections.abc.Mapping[str, object], ...]
]


class ClassLogger:
    """Descriptor that creates the default logger of a class on first use.

    It is a non-data descriptor, so a ``logger`` that is assigned in a class
    body or on a class is found first, for that class and its subclasses.
    Without one, every class asks its ``_create_logger`` classmethod for its
    logger. The answer is cached on the class itself, under a private name
    that is read from the namespace of the class, so a subclass never reads
    the cache of its parent.

    A ``logger`` of a class that comes after the holder of the descriptor
    in the method resolution order, such as a mixin listed after
    ``Logged``, would be hidden by it. The descriptor looks those classes
    up first and returns their ``logger``, bound as an attribute lookup
    binds it, so such a mixin's logger is used as it was in 4.2.2.

    Nothing is created when a class is defined. A logger that exists at
    import time is disabled by a later ``logging.config.dictConfig``.
    """

    def __get__(self, instance: object, owner: type[typing.Any]) -> typing.Any:
        """Return the logger of ``owner``, creating it on the first call.

        The classes after the holder of this descriptor are found once per
        method resolution order of ``owner`` and kept on ``owner``, because
        every log call asks for the logger, and walking the whole order
        each time made a disabled ``Logged.info`` twice as slow as in
        4.2.2.
        """
        # Both caches are read as class attributes, which is several times
        # faster than a read of the namespace. A subclass inherits them, so
        # each entry names what it belongs to: the method resolution order
        # of `owner`, which no other class has, and `owner` itself.
        # `DefaultLogger` holds entries that belong to no class, so the
        # lookup never misses and never reaches a `__getattr__` of a
        # metaclass. The names are those of `LATER_CACHE` and
        # `LOGGER_CACHE`. Another metaclass could see or refuse a class
        # attribute lookup in its `__getattribute__`, so its classes are
        # read from their namespace instead (PR85-R16-CLASS-CACHE-LOOKUP),
        # which the descriptor of `type` reads without asking the metaclass
        # (PR85-R17-CLASS-NAMESPACE-HOOK).
        kind: type = type(owner)
        namespace: collections.abc.Mapping[str, typing.Any] | None = None
        order: tuple[type, ...]
        later: _Later
        if kind is abc.ABCMeta or kind is type:
            order = owner.__mro__
            later = owner._python_utils_logger_later
        else:
            namespace = _namespace(owner)
            order = owner.__mro__
            later = namespace.get(LATER_CACHE, _NO_LATER)

        if later[0] is not order:
            later = (order, self._later_namespaces(order))
            setattr(owner, LATER_CACHE, later)

        for space in later[1]:
            if 'logger' in space:
                value: object = space['logger']
                binder: typing.Any = getattr(type(value), '__get__', None)
                return (
                    value if binder is None else binder(value, instance, owner)
                )

        cached: _Cached = (
            owner._python_utils_logger
            if namespace is None
            else namespace.get(LOGGER_CACHE, _NO_LOGGER)
        )
        if cached[0] is not owner:
            # A class whose hook was bypassed is resolved first, so that
            # `_create_logger` is the one of its backend.
            backend(owner)
            cached = (owner, owner._create_logger())
            setattr(owner, LOGGER_CACHE, cached)

        return cached[1]

    def _later_namespaces(
        self, order: tuple[type, ...]
    ) -> tuple[collections.abc.Mapping[str, object], ...]:
        """Return the namespaces after the holder of this descriptor.

        A ``logger`` in one of them is not hidden by this descriptor, as it
        was not in 4.2.2. The namespace of ``object`` is left out, since
        nothing can be assigned to it.

        Args:
            order: The method resolution order of the class that is asked.

        Returns:
            The namespaces of the classes after the first one whose
            ``logger`` is this descriptor, in order.
        """
        spaces: list[collections.abc.Mapping[str, object]] = []
        later: bool = False
        for klass in order:
            space: collections.abc.Mapping[str, object] = _namespace(klass)
            if later:
                if klass is not object:
                    spaces.append(space)
            else:
                later = space.get('logger') is self

        return tuple(spaces)


class DefaultLogger:
    """The class that holds the default ``logger`` lookup.

    A class that has it among its bases, after ``LoggerBase``, gets the
    logger of its ``_create_logger`` classmethod unless another class in
    its method resolution order, before or after this one, has a
    ``logger`` of its own.
    """

    if typing.TYPE_CHECKING:
        logger: typing.Any
    else:
        logger = ClassLogger()

    #: The cache entries that belong to no class, which every subclass
    #: finds until it has its own (``LATER_CACHE``, ``LOGGER_CACHE``).
    _python_utils_logger_later: typing.ClassVar[_Later] = _NO_LATER
    _python_utils_logger: typing.ClassVar[_Cached] = _NO_LOGGER

    def __init_subclass__(cls, **kwargs: typing.Any) -> None:
        """Take the logger and its methods from the last logging mixin.

        ``Logged`` and ``Logurud`` each name this class as a base. A class
        that inherits both got the default logger of the first and the
        methods of whichever defines them first, so a ``Logurud`` method
        could get a ``logging`` logger. In 4.2.2 each constructor assigned
        its logger and then called the next, so the mixin that comes last
        in the method resolution order won: ``loguru`` for
        ``(Logged, Logurud)`` and ``logging`` for ``(Logurud, Logged)``.
        Every method that an earlier mixin defines, and that the class
        would find there, is taken from the classes after that mixin
        instead (PR85-R10-LOGGER-01). An attribute of the class itself or
        of a class before the mixins is kept, and so is an explicit
        ``logger``.

        A base before this one whose ``__init_subclass__`` does not call
        ``super()`` keeps this from running. ``backend`` then does the
        same on first use (PR85-R13-LOGGER-INIT-SUBCLASS).

        Args:
            **kwargs: Passed on to the next ``__init_subclass__``.
        """
        super().__init_subclass__(**kwargs)
        _resolve(cls)


#: ``dict.get`` itself, which a subclass of ``dict`` that an instance
#: dictionary can be does not replace.
_dict_get: collections.abc.Callable[
    [dict[str, object], str, object], object
] = dict.__dict__['get']

#: The ``__dict__`` slot of ``DefaultLogger``, which gives the dictionary of
#: an instance of any subclass.
_instance_dictionary: collections.abc.Callable[[object], dict[str, object]] = (
    _namespace(DefaultLogger)['__dict__'].__get__
)


def backend(cls: type) -> type:
    """Return the logging mixin whose logger and methods ``cls`` uses.

    A method of an earlier mixin that is reached anyway, through a
    ``super()`` call of a method that the class defines itself, asks this
    whether to hand the call on to the next class in the method resolution
    order (PR85-R11-LOGGER-SUPER, PR85-R12-LOGGER-MRO).

    A class that ``DefaultLogger.__init_subclass__`` did not run for, as a
    framework base that skips ``super()`` causes, would inherit the marker
    of its first mixin. It is resolved here instead, from its own method
    resolution order, on the first call (PR85-R13-LOGGER-INIT-SUBCLASS).

    Args:
        cls: A subclass of ``DefaultLogger``.

    Returns:
        The last of ``Logged`` and ``Logurud`` in the method resolution
        order of ``cls``.
    """
    return marker(cls)[1]


def marker(cls: type) -> Marker:
    """Return the ``Marker`` of ``cls``, resolving the class if needed.

    Args:
        cls: A subclass of ``DefaultLogger``.

    Returns:
        The marker for the current method resolution order of ``cls``.
    """
    found: Marker = getattr(cls, BACKEND)
    if found[0] is cls.__mro__:
        return found

    return _resolve(cls)


def _resolve(cls: type) -> Marker:
    """Take the logger and methods of ``cls`` from its last logging mixin.

    Every method that an earlier mixin defines, and that ``cls`` would
    find there, is assigned to ``cls`` from the classes after that mixin.
    An attribute of ``cls`` itself or of a class before the mixins is
    kept, and so is an explicit ``logger``. The marker is set last, so a
    thread that finds it finds the methods as well.

    Args:
        cls: A subclass of ``DefaultLogger``.

    Returns:
        The new marker of ``cls``.
    """
    order: tuple[type, ...] = cls.__mro__
    mixins: list[type] = [
        klass for klass in order if DefaultLogger in klass.__bases__
    ]
    if len(mixins) > 1:
        _copy_methods(cls, order, mixins)

    last: type = mixins[-1]
    found: Marker = (order, last, _between(order, last))
    setattr(cls, BACKEND, found)
    return found


def _copy_methods(
    cls: type, order: tuple[type, ...], mixins: list[type]
) -> None:
    """Assign the methods of the earlier mixins that ``cls`` would find.

    Each comes from the first class after its mixin in ``order`` that
    defines it. A method that ``_resolve`` assigned to a class before, to
    ``cls`` or to one of its bases, does not count as defined there, so
    ``class Child(Both, Other)`` gets the override of ``Other`` that
    comes first after the mixin in its own MRO, not the one that was
    copied onto ``Both`` for the MRO of ``Both``
    (PR85-R15-INHERITED-DISPATCH). A copy of an earlier resolution of
    ``cls`` that is no longer needed is removed.

    Args:
        cls: A subclass of ``DefaultLogger``.
        order: The method resolution order of ``cls``.
        mixins: The logging mixins in ``order``, more than one.
    """
    copies: dict[str, object] = _mixin_copies(cls, order, mixins)
    # A copy of a base that the direct lookup of `cls` would reach before
    # the class that defines the name gets an entry of `cls` in front of
    # it, so a lookup on an instance of a resolved class never reaches the
    # copy of another class, which `_CopiedData` relies on to tell it from
    # a `super()` lookup (PR85-R24-SUPER-INSTANCE-SHADOW).
    for name in _shadowing_copies(order):
        if name in copies:
            continue
        definer: type | None = _definer(order, name)
        # The copy of the base was taken from a class after it in its
        # order, which is part of this order, so a definition is found.
        assert definer is not None
        copies[name] = _copy_of(cls, name, _namespace(definer)[name])

    own: collections.abc.Mapping[str, typing.Any] = _namespace(cls)
    earlier: dict[str, object] = own.get(COPIES, {})
    for name, value in earlier.items():
        if name not in copies and own.get(name) is value:
            delattr(cls, name)
    for name, value in copies.items():
        setattr(cls, name, value)
    setattr(cls, COPIES, copies)


def _mixin_copies(
    cls: type, order: tuple[type, ...], mixins: list[type]
) -> dict[str, object]:
    """Return the entries for the methods of the earlier mixins.

    Args:
        cls: A subclass of ``DefaultLogger``.
        order: The method resolution order of ``cls``.
        mixins: The logging mixins in ``order``, more than one.

    Returns:
        The entry for each method that an earlier mixin defines and that
        ``cls`` would find there, taken from the first class after that
        mixin that defines it.
    """
    copies: dict[str, object] = {}
    for mixin in mixins[:-1]:
        for name, value in list(_namespace(mixin).items()):
            # The methods only: no special names and no state, such as
            # the `_abc_impl` that `abc.ABCMeta` sets after this. The
            # type decides, never the `__class__` that the value reports
            # (R13-C).
            if name.startswith('__') or not issubclass(
                type(value),
                (classmethod, staticmethod, types.FunctionType),
            ):
                continue
            if _definer(order, name) is not mixin:
                continue
            later: type | None = _definer(
                order[order.index(mixin) + 1 :], name
            )
            if later is None:
                continue
            copies[name] = _copy_of(cls, name, _namespace(later)[name])

    return copies


def _copy_of(cls: type, name: str, found: object) -> object:
    """Return the entry that ``_copy_methods`` assigns to ``cls``.

    The log methods are the ones that an override reaches through
    ``super()``. The helpers that they call stay plain copies, as a log
    call looks several of them up, and a class that skipped its resolution
    is resolved by the first log method that it reaches
    (PR85-R20-LOGGER-COPIED-SUPER). A data descriptor, such as a property
    with a setter, gets a copy that is one as well, so it comes before the
    instance dictionary and an assignment and a deletion reach it
    (PR85-R21-LOGGER-DATA-DESCRIPTOR).

    Args:
        cls: The class that the entry is assigned to.
        name: The name of the attribute.
        found: The attribute, as the namespace of its class holds it.

    Returns:
        The entry.
    """
    if name.startswith('_'):
        return found

    kind: type[_Copied] = (
        _CopiedData if _is_data_descriptor(found) else _Copied
    )
    return kind(cls, name, found)


def _shadowing_copies(order: tuple[type, ...]) -> list[str]:
    """Return the names whose direct lookup along ``order`` finds a copy.

    Args:
        order: The method resolution order of a class.

    Returns:
        Each name that a base copied, where that copy is the first entry
        for the name after the class itself, and the class has no entry of
        its own other than a copy of an earlier resolution.
    """
    candidates: dict[str, None] = {}
    for klass in order[1:]:
        candidates.update(dict.fromkeys(_namespace(klass).get(COPIES, {})))

    names: list[str] = []
    for name in candidates:
        if _definer(order[:1], name) is not None:
            continue
        # A copy is only made for a name that a logging mixin in this
        # order defines, so a class holds it.
        first: type = next(
            klass for klass in order[1:] if name in _namespace(klass)
        )
        if _definer((first,), name) is None:
            names.append(name)

    return names


#: The ``__get__`` of the type of a method, as it is called.
_Binder = collections.abc.Callable[[object, object, typing.Any], object]


class _Copied:
    """A log method that ``_resolve`` assigned to a class, by its own lookup.

    The lookup through the class it was assigned to gives the method, as
    the copy itself did. A subclass reaches the copy only through a
    ``super()`` call of an override of its own, or before it is resolved,
    when a base skipped ``DefaultLogger.__init_subclass__``. The copy was
    made for the method resolution order of the class it was assigned to,
    so the subclass got the method of that order instead of the one that
    4.2.2 found in its own. The method is looked up in the order of the
    subclass then, after the class that holds the copy, past the logging
    mixin that the subclass does not use (PR85-R20-LOGGER-COPIED-SUPER).
    """

    __slots__ = ('binder', 'holder', 'method', 'name')

    def __init__(self, holder: type, name: str, method: object) -> None:
        """Keep the class, the name and the method that was copied.

        Args:
            holder: The class that the copy is assigned to.
            name: The name of the method.
            method: The method, as the namespace of its class holds it,
                or another attribute, such as a ``None`` that stands for
                no method.
        """
        self.holder: type = holder
        self.name: str = name
        self.method: object = method
        self.binder: _Binder | None = _binder(method)

    def __get__(
        self, instance: object, owner: type | None = None, /
    ) -> typing.Any:
        """Return the method that the lookup through ``owner`` should find.

        Args:
            instance: The instance that the method is looked up on, or
                ``None`` for a lookup on the class.
            owner: The class that the method is looked up on.

        Returns:
            The method, bound as its own descriptor binds it.
        """
        klass: type = type(instance) if owner is None else owner
        if klass is self.holder:
            # `_bound` inlined: this runs on every log call of the class
            # that holds the copy.
            binder: _Binder | None = self.binder
            if binder is None:
                return self.method
            return binder(self.method, instance, owner)

        method: object = _method_for(klass, self.holder, self.name)
        return _bound(_binder(method), method, instance, owner)

    def selected(self, instance: object) -> object:
        """Return the attribute that the class of ``instance`` should find.

        Args:
            instance: The instance that the attribute is looked up on.

        Returns:
            The attribute, as the namespace of its class holds it.
        """
        klass: type = type(instance)
        if klass is self.holder:
            return self.method

        return _method_for(klass, self.holder, self.name)


class _CopiedData(_Copied):
    """A copy of a data descriptor, such as a property with a setter.

    An assignment and a deletion go to the descriptor that the lookup
    through the class of the instance gives, as ``__get__`` does for a
    read (PR85-R21-LOGGER-DATA-DESCRIPTOR). A class that is resolved for
    that gets its own copy, so when that descriptor is none, as in 4.2.2
    the value is set in the instance dictionary or deleted from it.
    """

    __slots__ = ()

    def __get__(
        self, instance: object, owner: type | None = None, /
    ) -> typing.Any:
        """Read the attribute as the lookup through ``owner`` would.

        The copy is a data descriptor, which Python asks before the
        instance dictionary. The descriptor that the class finds might not
        be one, or have no ``__get__``, and Python takes the value of the
        instance dictionary first then, as it does here
        (PR85-R22-LOGGER-DESCRIPTOR-READ-PRECEDENCE).

        Args:
            instance: The instance that the attribute is read on, or
                ``None`` for a read on the class.
            owner: The class that the attribute is read on.

        Returns:
            The value, as Python gives it for the descriptor of the class.
        """
        klass: type = type(instance) if owner is None else owner
        descriptor: object
        binder: _Binder | None
        data: bool
        through_super: bool = False
        if klass is self.holder:
            descriptor, binder, data = self.method, self.binder, True
        else:
            # Decided before `_method_for`, which may resolve `klass` and
            # give it entries of its own.
            through_super = _held_before(klass, self.holder, self.name)
            descriptor = _method_for(klass, self.holder, self.name)
            binder, data = _binder(descriptor), _is_data_descriptor(descriptor)
        if (
            instance is not None
            and not through_super
            and (binder is None or not data)
        ):
            stored: object = _instance_value(instance, self.name)
            if stored is not _ABSENT:
                return stored

        return _bound(binder, descriptor, instance, owner)

    def __set__(self, instance: object, value: object, /) -> None:
        """Assign ``value`` through the descriptor of the class.

        Args:
            instance: The instance that the attribute is assigned on.
            value: The new value.
        """
        descriptor: object = self.selected(instance)
        setter: object = _special(descriptor, '__set__')
        if setter is _ABSENT:
            self.instead(instance).__setattr__(instance, self.name, value)
        else:
            typing.cast('collections.abc.Callable[..., object]', setter)(
                instance, value
            )

    def __delete__(self, instance: object, /) -> None:
        """Delete the attribute through the descriptor of the class.

        Args:
            instance: The instance that the attribute is deleted on.
        """
        descriptor: object = self.selected(instance)
        deleter: object = _special(descriptor, '__delete__')
        if deleter is _ABSENT:
            self.instead(instance).__delattr__(instance, self.name)
        else:
            typing.cast('collections.abc.Callable[..., object]', deleter)(
                instance
            )

    def instead(self, instance: object) -> type[object]:
        """Return ``object`` once the class has a copy of its own.

        ``selected`` resolved a class that is not the holder, which gives
        it a copy of its own, so the lookup through it finds that copy and
        no longer this one.

        Args:
            instance: The instance that has no descriptor to go to.

        Returns:
            ``object``, whose ``__setattr__`` and ``__delattr__`` reach the
            instance dictionary past the copy of the class itself.

        Raises:
            AttributeError: For an instance of the holder, whose lookup
                finds this copy, as Python refuses a data descriptor
                without the method.
        """
        if type(instance) is self.holder:
            message: str = f'{self.name} of this object cannot be changed'
            raise AttributeError(message)

        return object


class _Absent:
    """The type of ``_ABSENT``."""

    __slots__ = ()


#: What ``_type_attribute`` and ``_instance_value`` return for a name that
#: is not there. A class can set a special method to ``None``, which
#: Python then calls, where it skips one that is absent
#: (PR85-R22-LOGGER-DESCRIPTOR-BINDING).
_ABSENT: typing.Final[_Absent] = _Absent()


def _held_before(klass: type, holder: type, name: str) -> bool:
    """Tell whether a class before ``holder`` in ``klass`` holds ``name``.

    Python gives a descriptor's ``__get__`` the same instance and class
    for a lookup on the instance and for a ``super()`` lookup, so the copy
    tells them apart by where it sits. A direct lookup finds the first
    class in the order that holds the name, and a resolved class has an
    entry of its own in front of any copy of a base (``_copy_methods``).
    So when a class before ``holder`` holds the name, the copy was reached
    past it, by ``super()``, which never reads the instance dictionary
    (PR85-R24-SUPER-INSTANCE-SHADOW). A class that is not resolved yet has
    no such entry, so the first ``super()`` lookup through it is taken as a
    direct one.

    The keys are read by iteration and only an exact ``str`` is compared,
    as a lookup by name would run the ``__eq__`` of a key of a ``str``
    subclass with the hash of ``name``. Such a key does not count as
    holding the name.

    Args:
        klass: The class of the instance of the lookup.
        holder: The class that holds the copy, in the order of ``klass``.
        name: The name of the attribute.

    Returns:
        Whether the lookup was a ``super()`` lookup.
    """
    order: tuple[type, ...] = type.__dict__['__mro__'].__get__(klass)
    before: collections.abc.Iterable[type] = itertools.takewhile(
        lambda owner: owner is not holder, order
    )
    return any(
        type(key) is str and key == name
        for owner in before
        for key in _namespace(owner)
    )


def _type_attribute(value: object, name: str) -> object:
    """Return the attribute ``name`` of the type of ``value``, unbound.

    Args:
        value: An attribute of a class.
        name: The name of a special method, such as ``__get__``.

    Returns:
        What the type of ``value`` or the first of its bases that defines
        ``name`` holds, or ``_ABSENT`` when none does.
    """
    for kind in type.__dict__['__mro__'].__get__(type(value)):
        space: collections.abc.Mapping[str, typing.Any] = _namespace(kind)
        if name in space:
            found: object = space[name]
            return found

    return _ABSENT


def _special(descriptor: object, name: str) -> object:
    """Return the special method ``name`` of ``descriptor``, bound.

    Python binds the special method of a descriptor that it calls through
    the type of that method, so a ``staticmethod`` gets only the arguments
    and a ``classmethod`` the type of the descriptor
    (PR85-R22-LOGGER-DESCRIPTOR-BINDING). A method whose type has no
    ``__get__``, such as a ``None``, is called as it is.

    Args:
        descriptor: The attribute that the class holds.
        name: The name of the special method, such as ``__set__``.

    Returns:
        The method, ready to be called with the remaining arguments, or
        ``_ABSENT`` when the type of ``descriptor`` has none.
    """
    method: object = _type_attribute(descriptor, name)
    if method is _ABSENT:
        return _ABSENT

    binder: object = _type_attribute(method, '__get__')
    if binder is _ABSENT:
        return method

    bind: collections.abc.Callable[[object, object, type], object] = (
        typing.cast(
            'collections.abc.Callable[[object, object, type], object]', binder
        )
    )
    return bind(method, descriptor, type(descriptor))


def _call_none(value: object, instance: object, owner: object) -> object:
    """Call the ``__get__`` that a class set to ``None``, as Python does.

    Args:
        value: The attribute that the class holds.
        instance: The instance of the lookup, or ``None``.
        owner: The class of the lookup.

    Returns:
        Nothing: calling ``None`` raises the ``TypeError`` that Python
        raises.
    """
    getter: typing.Any = None
    return getter(value, instance, owner)


class _GetProbe:
    """A descriptor whose ``__get__`` counts the arguments it is given."""

    @staticmethod
    def __get__(*arguments: object) -> int:
        """Return the number of arguments.

        Args:
            *arguments: What the interpreter passes.

        Returns:
            Two when the interpreter binds ``__get__`` through its type,
            three when it passes the descriptor as well.
        """
        return len(arguments)


class _GetProbeHost:
    """A class whose ``probe`` lookup calls ``_GetProbe.__get__``."""

    probe: typing.ClassVar[object] = _GetProbe()


#: Whether the interpreter binds the ``__get__`` that the type of a
#: descriptor holds before calling it, for a lookup on an instance and for
#: one on a class. PyPy does for an instance, so a ``staticmethod`` gets
#: the instance and the owner only. CPython calls it as it is, with the
#: descriptor first, and so does PyPy for a class.
_BINDS_GET_FOR_INSTANCE: typing.Final[bool] = _GetProbeHost().probe == 2
_BINDS_GET_FOR_CLASS: typing.Final[bool] = _GetProbeHost.probe == 2

#: The types of a ``__get__`` that both ways call alike, such as the
#: function of a class written in Python and the builtin ``__get__`` of a
#: ``classmethod``.
_UNBOUND_CALLS: tuple[type, ...] = (
    types.FunctionType,
    types.WrapperDescriptorType,
    types.MethodDescriptorType,
)


def _bound_get(value: object, instance: object, owner: object) -> object:
    """Call the ``__get__`` of the type of ``value`` as the interpreter does.

    Args:
        value: The attribute that the class holds.
        instance: The instance of the lookup, or ``None``.
        owner: The class of the lookup.

    Returns:
        What the ``__get__`` returns.
    """
    call: collections.abc.Callable[..., object]
    if _BINDS_GET_FOR_CLASS if instance is None else _BINDS_GET_FOR_INSTANCE:
        call = typing.cast(
            'collections.abc.Callable[..., object]',
            _special(value, '__get__'),
        )
        return call(instance, owner)

    call = typing.cast(
        'collections.abc.Callable[..., object]',
        _type_attribute(value, '__get__'),
    )
    return call(value, instance, owner)


def _binder(value: object) -> _Binder | None:
    """Return the ``__get__`` of the type of ``value``, as Python calls it.

    CPython calls the ``__get__`` that the type holds with the descriptor
    first, without binding it, unlike ``__set__`` and ``__delete__``, and
    PyPy binds it for a lookup on an instance, as
    ``_BINDS_GET_FOR_INSTANCE`` and ``_BINDS_GET_FOR_CLASS`` tell.

    Args:
        value: An attribute of a class.

    Returns:
        The ``__get__`` that the type of ``value`` or one of its bases
        defines, ``_bound_get`` when the interpreter binds one of another
        kind, ``_call_none`` for one set to ``None``, or ``None`` when
        none does.
    """
    found: object = _type_attribute(value, '__get__')
    if found is _ABSENT:
        return None
    if found is None:
        return _call_none

    kind: type = type(found)
    binds: bool = _BINDS_GET_FOR_INSTANCE or _BINDS_GET_FOR_CLASS
    if binds and not any(kind is plain for plain in _UNBOUND_CALLS):
        return _bound_get

    return typing.cast('_Binder', found)


def _is_data_descriptor(value: object) -> bool:
    """Tell whether the type of ``value`` can assign or delete through it.

    Args:
        value: An attribute of a class.

    Returns:
        Whether the type of ``value`` or one of its bases defines
        ``__set__`` or ``__delete__``, as Python finds them, also as
        ``None``.
    """
    return (
        _type_attribute(value, '__set__') is not _ABSENT
        or _type_attribute(value, '__delete__') is not _ABSENT
    )


def _instance_value(instance: object, name: str) -> object:
    """Return the value of ``name`` in the dictionary of ``instance``.

    The dictionary is the one that Python reads, which ``DefaultLogger``
    gives every instance of a logging class, not a ``__dict__`` attribute
    that a class defines.

    Args:
        instance: An instance of a subclass of ``DefaultLogger``.
        name: The name of the attribute.

    Returns:
        The value, or ``_ABSENT`` when the dictionary has no such key.
    """
    dictionary: dict[str, object] = _instance_dictionary(instance)
    # `dict.get` itself, as Python reads the entry, and not a `get` of a
    # `dict` subclass that the instance was given as its `__dict__`
    # (PR85-R24-INSTANCE-DICT-GET-HOOK).
    return _dict_get(dictionary, name, _ABSENT)


def _bound(
    binder: _Binder | None,
    value: object,
    instance: object,
    owner: type | None,
) -> object:
    """Return ``value`` as the lookup of a class attribute gives it.

    Args:
        binder: The ``__get__`` of the type of ``value``, or ``None``.
        value: The attribute, as the namespace of its class holds it.
        instance: The instance of the lookup, or ``None``.
        owner: The class of the lookup.

    Returns:
        ``value`` bound by ``binder``, or ``value`` itself without one.
    """
    if binder is None:
        return value

    return binder(value, instance, owner)


def _method_for(klass: type, holder: type, name: str) -> object:
    """Return the method ``name`` of ``klass`` after ``holder`` in its MRO.

    The first class after ``holder`` that defines it counts, past the
    copies of earlier resolutions and past a logging mixin that
    ``klass`` does not log through, whose method is taken from the
    classes after that mixin, as ``_copy_methods`` takes it. ``klass`` is
    resolved first when it was not.

    Args:
        klass: The class that the lookup runs for.
        holder: A class in the method resolution order of ``klass``.
        name: The name of the method.

    Returns:
        The method, as the namespace of its class holds it.
    """
    order: tuple[type, ...]
    last: type
    order, last, _ = marker(klass)
    found: type | None = _definer(order[order.index(holder) + 1 :], name)
    # The copy of `holder` was made from a class after it in this order,
    # as the method resolution order of `klass` keeps that of `holder`,
    # so a class that defines the method is always found.
    assert found is not None
    while found is not last and DefaultLogger in found.__bases__:
        found = _definer(order[order.index(found) + 1 :], name)
        assert found is not None

    return _namespace(found)[name]


def _between(
    order: tuple[type, ...], mixin: type
) -> tuple[collections.abc.Mapping[str, object], ...]:
    """Return the namespaces between ``mixin`` and its next own base.

    A method that one of these classes defines comes before the one of
    the base of ``mixin`` in ``order``, as an override that ``super()``
    reaches first (PR85-R14-LOGGER-COOPERATIVE). The namespaces are live
    views, so a method assigned to such a class later is seen.

    Args:
        order: A method resolution order with ``mixin`` in it.
        mixin: The logging mixin of the class.

    Returns:
        The namespaces of the classes after ``mixin`` in ``order`` and
        before the first class that ``mixin`` itself inherits.
    """
    own: tuple[type, ...] = mixin.__mro__
    # The next base of `mixin` always follows it in `order`, mostly right
    # after it, and `object` is one of them, so the search ends there.
    start: int = order.index(mixin) + 1
    end: int = start
    while order[end] not in own:
        end += 1

    return tuple(map(vars, order[start:end]))


def _definer(order: tuple[type, ...], name: str) -> type | None:
    """Return the first class in ``order`` whose namespace defines ``name``.

    A method that ``_resolve`` copied onto a class is not a definition of
    that class, while an attribute that replaced the copy is.

    Args:
        order: Classes, in the order in which they are searched.
        name: An attribute name.

    Returns:
        The class, or ``None`` when none holds it.
    """
    for klass in order:
        space: collections.abc.Mapping[str, typing.Any] = _namespace(klass)
        if name not in space:
            continue
        copies: dict[str, object] = space.get(COPIES, {})
        if name not in copies or copies[name] is not space[name]:
            return klass

    return None
