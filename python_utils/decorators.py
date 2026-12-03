"""
This module provides various utility decorators for Python functions
and methods.

The decorators include:

1. `set_attributes`: Sets attributes on functions and classes.
2. `listify`: Converts any generator to a list or other collection.
3. `sample`: Limits calls to a function based on a sample rate.
4. `wraps_classmethod`: Wraps classmethods with type info from a
   regular method.

Each decorator is designed to enhance the functionality of Python
functions and methods in a simple and reusable manner.
"""

import abc
import collections.abc
import contextlib
import functools
import logging
import math
import random
import typing

from python_utils import _special

_T = typing.TypeVar('_T')
_P = typing.ParamSpec('_P')

#: Logger of this module. The module-level `logging.debug()` writes to the
#: root logger and installs a handler on it when it has none, which is the
#: application's decision to make.
_logger: logging.Logger = logging.getLogger(__name__)


def set_attributes(
    **kwargs: typing.Any,
) -> collections.abc.Callable[..., typing.Any]:
    """Decorator to set attributes on functions and classes.

    A common usage for this pattern is the Django Admin where
    functions can get an optional short_description. To illustrate:

    Example from the Django admin using this decorator:
    https://docs.djangoproject.com/en/3.0/ref/contrib/admin/#django.contrib.admin.ModelAdmin.list_display

    Our simplified version:

    >>> @set_attributes(short_description='Name')
    ... def upper_case_name(self, obj):
    ...     return ('%s %s' % (obj.first_name, obj.last_name)).upper()

    The standard Django version:

    >>> def upper_case_name(obj):
    ...     return ('%s %s' % (obj.first_name, obj.last_name)).upper()

    >>> upper_case_name.short_description = 'Name'

    """

    def _set_attributes(
        function: collections.abc.Callable[_P, _T],
    ) -> collections.abc.Callable[_P, _T]:
        """Attach the captured ``kwargs`` as attributes on ``function``."""
        for key, value in kwargs.items():
            setattr(function, key, value)
        return function

    return _set_attributes


def listify(
    collection: collections.abc.Callable[
        [collections.abc.Iterable[_T]], collections.abc.Collection[_T]
    ] = list,
    allow_empty: bool = True,
) -> collections.abc.Callable[
    [collections.abc.Callable[..., collections.abc.Iterable[_T] | None]],
    collections.abc.Callable[..., collections.abc.Collection[_T]],
]:
    """
    Convert any generator to a list or other type of collection.

    A function that returns `None` counts as empty. With `allow_empty` the
    `collection` is then called with an empty tuple, so `list` or `set`
    gives an empty collection and a `collection` that writes its argument,
    such as `str`, gives `'()'`. With `allow_empty=False` it raises a
    `TypeError`. The `None` is all that `allow_empty` looks at: a generator
    that yields nothing gives an empty collection either way.

    >>> @listify()
    ... def generator():
    ...     yield 1
    ...     yield 2
    ...     yield 3

    >>> generator()
    [1, 2, 3]

    >>> @listify()
    ... def empty_generator():
    ...     pass

    >>> empty_generator()
    []

    >>> @listify(allow_empty=False)
    ... def empty_generator_not_allowed():
    ...     pass

    >>> empty_generator_not_allowed()  # doctest: +ELLIPSIS
    Traceback (most recent call last):
    ...
    TypeError: ... `allow_empty` is `False`

    >>> @listify(allow_empty=False)
    ... def generator_without_items():
    ...     yield from ()

    >>> generator_without_items()
    []

    >>> @listify(collection=set)
    ... def set_generator():
    ...     yield 1
    ...     yield 1
    ...     yield 2

    >>> set_generator()
    {1, 2}

    >>> @listify(collection=dict)
    ... def dict_generator():
    ...     yield 'a', 1
    ...     yield 'b', 2

    >>> dict_generator()
    {'a': 1, 'b': 2}
    """

    def _listify(
        function: collections.abc.Callable[
            ..., collections.abc.Iterable[_T] | None
        ],
    ) -> collections.abc.Callable[..., collections.abc.Collection[_T]]:
        """Materialize ``function``'s result into ``collection``."""

        @functools.wraps(function)
        def __listify(
            *args: typing.Any, **kwargs: typing.Any
        ) -> collections.abc.Collection[_T]:
            """Call ``function`` and gather its result into ``collection``."""
            result: collections.abc.Iterable[_T] | None = function(
                *args, **kwargs
            )
            if result is None:
                if allow_empty:
                    # An empty tuple and not an iterator over one: a
                    # factory such as `str` or `len` wants the real thing.
                    return collection(())
                else:
                    raise TypeError(
                        f'{_special.describe(function)} returned `None` and '
                        '`allow_empty` is `False`'
                    )
            else:
                return collection(result)

        return __listify

    return _listify


def _rate_type_error(sample_rate: object) -> TypeError:
    """Return the error for a sample rate that is not a real number."""
    return TypeError(
        'sample_rate must be a number between 0 and 1, not '
        f'{_special.describe_class(sample_rate)}: '
        f'{_special.describe(sample_rate)}'
    )


def _snapshot_rate(sample_rate: object) -> typing.Any:
    """Read a sample rate once, as the plain number it stands for.

    Raises:
        TypeError: If the rate is not a number.
    """
    # An object that is no number can still order itself between 0 and 1,
    # so its type is asked before the range.
    if _special.converts_as_number(sample_rate):
        with contextlib.suppress(TypeError, ValueError):
            return _special.snapshot(sample_rate)
    raise _rate_type_error(sample_rate)


class _FractionRate:
    """A ``Fraction`` rate, compared by its numerator and denominator.

    The comparisons of ``fractions.Fraction`` ask ``numbers.Rational``
    about the other operand, and on a miss of the cache of ``ABCMeta``
    that walks every subclass of it, those of the caller included, as
    PyPy does (TIME-R9-7). ``random.random() < rate`` reaches ``__gt__``
    here instead, which compares exactly as the ``Fraction`` compared:
    the float as the ratio of two ints.
    """

    __slots__ = ('denominator', 'numerator')

    def __init__(self, numerator: int, denominator: int) -> None:
        """Keep the two ints of the rate, the denominator above zero."""
        self.numerator: int = numerator
        self.denominator: int = denominator

    def __gt__(self, other: object) -> bool:
        """Tell whether the rate is above a float or an int, exactly."""
        ratio: tuple[int, int]
        if type(other) is int:
            ratio = (other, 1)
        elif type(other) is float and math.isfinite(other):
            ratio = float.as_integer_ratio(other)
        elif type(other) is float:
            # Above nan never, above infinity never, above -inf always.
            return other < 0
        else:
            return NotImplemented
        return self.numerator * ratio[1] > ratio[0] * self.denominator


def _fraction_rate(rate: typing.Any) -> _FractionRate | None:
    """Return a plain ``Fraction`` rate as a ``_FractionRate``, or None."""
    parts: tuple[typing.Any, typing.Any] | None = _special.fraction_parts(rate)
    if parts is None:
        return None
    return _FractionRate(parts[0], parts[1])


def sample(
    sample_rate: float,
) -> collections.abc.Callable[
    [collections.abc.Callable[_P, _T]],
    collections.abc.Callable[_P, _T | None],
]:
    """
    Limit calls to a function based on given sample rate.
    The share of calls that reach the function will be roughly equal to
    sample_rate, which is a fraction between 0 and 1.

    Usage:

    >>> @sample(0.5)
    ... def demo_function(*args, **kwargs):
    ...     return 1

    Calls to *demo_function* will be limited to 50% approximately.

    The rate is checked when the decorator is created. A number outside 0
    to 1, such as a percentage, raises ``ValueError`` and so does nan.
    Anything that is not a number raises ``TypeError``. The rate is read
    once, as the plain number it stores, or as the float that its
    ``__float__`` gives for a number of another type, and that number is
    what each call is compared with. The comparisons of the rate itself are
    never asked.

    >>> sample(50)
    Traceback (most recent call last):
        ...
    ValueError: sample_rate must be a fraction between 0 and 1: 50
    """
    # An object that is no number can still order itself between 0 and 1,
    # so its type is asked before the range. The rate is then read once, as
    # the plain number it stores or converts to, and the range check and
    # every call compare that number: the ordering of the rate itself is
    # never asked.
    rate: typing.Any
    if type(sample_rate) is float or type(sample_rate) is int:
        # A plain number is its own snapshot, and nan fails the range check
        # by itself.
        rate = sample_rate
        in_range: bool = 0 <= rate <= 1
    else:
        rate = _snapshot_rate(sample_rate)
        fraction: _FractionRate | None = _fraction_rate(rate)
        if fraction is not None:
            # Checked by its ints: a `Fraction` asks `numbers.Rational`
            # when it is compared (TIME-R9-7).
            rate = fraction
            in_range = 0 <= fraction.numerator <= fraction.denominator
        else:
            # A nan is asked for first: comparing a `Decimal` nan raises
            # `decimal.InvalidOperation` in the default context.
            in_range = not _special.is_nan(rate) and 0 <= rate <= 1
    if not in_range:
        raise ValueError(
            'sample_rate must be a fraction between 0 and 1: '
            f'{_special.describe(sample_rate)}'
        )

    def _sample(
        function: collections.abc.Callable[_P, _T],
    ) -> collections.abc.Callable[_P, _T | None]:
        """Wrap ``function`` so it only runs on a sampled fraction of calls."""

        @functools.wraps(function)
        def __sample(*args: _P.args, **kwargs: _P.kwargs) -> _T | None:
            """Run ``function`` with probability ``sample_rate``, else skip."""
            if random.random() < rate:
                return function(*args, **kwargs)
            else:
                _logger.debug(
                    'Skipped execution of %r(%r, %r) due to sampling',
                    function,
                    args,
                    kwargs,
                )
                return None

        return __sample

    return _sample


#: Covariant return type of a wrapped classmethod.
_T_co = typing.TypeVar('_T_co', covariant=True)


class _ClassMethod(typing.Protocol[_P, _T_co]):
    """What ``wraps_classmethod`` returns, as the type checkers see it.

    To a type checker a classmethod under another decorator is a function
    with ``cls`` as its first parameter. This type can still be called
    that way, and as an attribute of a class it binds ``cls`` for a call
    on the class and for a call on an instance.
    """

    @abc.abstractmethod
    def __call__(
        self, cls: typing.Any, /, *args: _P.args, **kwargs: _P.kwargs
    ) -> _T_co:
        """Call the wrapped function with ``cls`` and the arguments."""

    @abc.abstractmethod
    def __get__(
        self, instance: object, owner: type | None = None, /
    ) -> collections.abc.Callable[_P, _T_co]:
        """Return the wrapped function with the class bound to it."""


def wraps_classmethod(
    wrapped: collections.abc.Callable[typing.Concatenate[typing.Any, _P], _T],
) -> collections.abc.Callable[
    [
        collections.abc.Callable[typing.Concatenate[typing.Any, _P], _T],
    ],
    _ClassMethod[_P, _T],
]:
    """Like ``functools.wraps``, but for wrapping classmethods.

    Copies the wrapped method's metadata (name, docstring and annotations) onto
    the wrapper, so a classmethod wrapper carries the type information of the
    regular method it stands in for. The type checkers see the result as a
    method that takes the parameters of ``wrapped`` without its ``self``,
    whether it is called on the class or on an instance.

    Args:
        wrapped: The method whose metadata should be copied onto the wrapper.

    Returns:
        A decorator that updates its wrapper with ``wrapped``'s metadata.
    """

    def _wraps_classmethod(
        wrapper: collections.abc.Callable[
            typing.Concatenate[typing.Any, _P], _T
        ],
    ) -> _ClassMethod[_P, _T]:
        """Copy ``wrapped``'s metadata onto ``wrapper`` and return it."""
        # For some reason `functools.update_wrapper` fails on some test
        # runs but not while running actual code
        with contextlib.suppress(AttributeError):
            functools.update_wrapper(
                wrapper,
                wrapped,
                # The annotations are handled below. Python 3.14 lists
                # `__annotate__` here where older versions list
                # `__annotations__`, so both names are left out.
                assigned=tuple(
                    a
                    for a in functools.WRAPPER_ASSIGNMENTS
                    if a not in ('__annotations__', '__annotate__')
                ),
            )
        # A copy, because the dictionary belongs to `wrapped` and that one
        # keeps its `self`.
        annotations: dict[str, typing.Any] = dict(
            getattr(wrapped, '__annotations__', {})
        )
        if annotations:
            # Drop `self`: the wrapper is a classmethod, so it takes no `self`.
            annotations.pop('self', None)
            wrapper.__annotations__ = annotations

        return wrapper

    return _wraps_classmethod
