"""Values whose ``__class__`` raises, for the tests of type checks.

``isinstance`` asks a value for its ``__class__`` when its type is no
subclass of the class it is checked against, and believes the answer, so a
``__class__`` property is code of the caller that runs in the check. A check
by the type alone never asks it. These values raise ``ClassAskedError``
when it is asked.
"""

import importlib.util
import typing


class ClassAskedError(Exception):
    """Raised when the ``__class__`` of a value is asked."""


def _ask(value: object) -> typing.NoReturn:
    """Raise instead of naming the class."""
    raise ClassAskedError('__class__')


#: A plain class with a ``__class__`` that raises. Made with ``type()``,
#: because a ``__class__`` property in a class body overrides the one of
#: ``object`` with another signature.
Pretender: type = type(
    'Pretender', (), {'__class__': property(_ask), '__slots__': ()}
)


def _ask_when_armed(error: BaseException) -> type:
    """Raise once the error is armed, else name its class.

    The pure Python ``asyncio`` of PyPy asks an error for its class when a
    future takes it, so the error is armed only after that.
    """
    if BaseException.__getattribute__(error, '__dict__').get('armed'):
        _ask(error)
    return type(error)


#: An error with a ``__class__`` that raises once it is armed.
PretendingError: type = type(
    'PretendingError',
    (RuntimeError,),
    {'__class__': property(_ask_when_armed)},
)


def value() -> typing.Any:
    """Return a ``Pretender``, typed to pass where any argument goes."""
    return Pretender()


def error() -> BaseException:
    """Return a ``PretendingError``, not armed yet."""
    error: BaseException = PretendingError('failure')
    return error


def arm(error: BaseException) -> None:
    """Make the ``__class__`` of a ``PretendingError`` raise from now on."""
    BaseException.__getattribute__(error, '__dict__')['armed'] = True


def asked_outside(info: typing.Any, package: str) -> bool:
    """Tell whether a ``ClassAskedError`` came from code outside a package.

    ``info`` is the ``pytest.ExceptionInfo`` of the error. The frame before
    the property is the one whose ``isinstance`` asked.
    """
    path: str = str(info.traceback[-2].path)
    return f'/{package}/' not in path


#: Classes of ``compared`` whose hooks no longer raise, by identity.
_disarmed: list[type] = []


def disarm(cls: type) -> None:
    """Let a class of ``compared`` be compared and hashed from now on.

    A subclass of an abstract class such as ``Fraction`` stays in the
    ``__subclasses__`` that every later ``isinstance`` against the
    abstract class may walk, the pure Python ``abc`` of PyPy comparing
    each with ``==``, so a test disarms it when it is done.
    """
    _disarmed.append(cls)


def _armed(cls: type) -> bool:
    """Tell whether the hooks of a class of ``compared`` still raise."""
    return not any(cls is known for known in _disarmed)


def _compare(cls: type, other: object) -> bool:
    """Raise instead of comparing a class."""
    if _armed(cls):
        raise ClassAskedError('__eq__ of the class')
    same: bool = object.__eq__(cls, other) is True
    return same


def _hash(cls: type) -> int:
    """Raise instead of hashing a class."""
    if _armed(cls):
        raise ClassAskedError('__hash__ of the class')
    return object.__hash__(cls)


def compared(base: type) -> type:
    """Return a subclass of ``base`` whose class cannot be compared.

    ``type(value) in (int, float)`` compares the classes with ``==``, which
    asks the metaclass of the class of ``value`` first, and ``in`` a set
    asks its ``hash``. A check by identity asks neither. The metaclass
    derives from the one of ``base``, as ``Fraction`` has ``ABCMeta``.
    """
    meta: type = type(
        f'Comparing{type(base).__name__}',
        (type(base),),
        {'__eq__': _compare, '__hash__': _hash},
    )
    cls: type = meta(f'Compared{base.__name__}', (base,), {})
    return cls


def other_fractions() -> typing.Any:
    """Return a second load of ``fractions``, not the one in ``sys.modules``.

    Its ``Fraction`` is another class than ``fractions.Fraction``, with
    the same slots, as a module loaded twice or reloaded has it.
    """
    spec: typing.Any = importlib.util.find_spec('fractions')
    module: typing.Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: The methods a check reads from the namespaces of a class.
_SCANNED: frozenset[str] = frozenset(
    ('__add__', '__radd__', '__mul__', '__rmul__', '__sub__', '__rsub__')
)


def _scan(cls: type, name: str) -> typing.Any:
    """Raise for a method that a check reads, find any other name."""
    if name in _SCANNED:
        raise ClassAskedError(f'{name} through the metaclass')
    return type.__getattribute__(cls, name)


def _check_subclass(cls: type, subclass: type) -> bool:
    """Raise instead of telling whether a class is a subclass."""
    raise ClassAskedError('__subclasscheck__ of the class')


def scanned(base: type) -> type:
    """Return a subclass of ``base`` whose methods its metaclass guards.

    Reading an arithmetic method on the class, or asking ``issubclass``
    against it, runs the metaclass and raises. The bases and the
    namespaces, which the MRO walk reads, ask the metaclass nothing.
    """
    meta: type = type(
        f'Scanning{type(base).__name__}',
        (type(base),),
        {'__getattribute__': _scan, '__subclasscheck__': _check_subclass},
    )
    cls: type = meta(f'Scanned{base.__name__}', (base,), {})
    return cls
