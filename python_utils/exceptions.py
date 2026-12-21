"""
This module provides utility functions for raising and reraising exceptions.

Functions::

    raise_exception(exception_class, *args, **kwargs):
        Returns a function that raises an exception of the given type with
        the given arguments.

    reraise(*args, **kwargs):
        Reraises the current exception.
"""

import collections.abc
import typing

if typing.TYPE_CHECKING:
    # Type checkers see the import of 5.0.0, which made ``shown`` an
    # attribute of this module.
    from python_utils._shown import shown as shown
else:

    def __getattr__(name: str) -> typing.Any:
        """Import ``shown`` on first access, as 5.0.0 offered it (PEP 562).

        ``raise_exception`` imports it only for the error that needs it, so
        an import of this module does not load ``python_utils._shown``.

        Raises:
            AttributeError: For any other name.
        """
        if name == 'shown':
            from python_utils._shown import shown

            return shown

        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

    def __dir__() -> list[str]:
        """List the names of this module with ``shown``, as 5.0.0 did.

        Returns:
            The sorted names, ``shown`` included before its first access.
        """
        return sorted({*globals(), 'shown'})


def raise_exception(
    exception_class: type[BaseException],
    *args: typing.Any,
    **kwargs: typing.Any,
) -> collections.abc.Callable[..., None]:
    """
    Returns a function that raises an exception of the given type with the
    given arguments.

    >>> raise_exception(ValueError, 'spam')('eggs')
    Traceback (most recent call last):
        ...
    ValueError: spam

    The class is checked right away, because only a ``BaseException``
    subclass can be raised:

    >>> raise_exception(int, 5)
    Traceback (most recent call last):
        ...
    TypeError: exception_class is not a BaseException subclass: <class 'int'>

    The arguments are not checked before the returned function is called,
    because that would run the constructor of the exception one extra time.
    Arguments that the class does not take therefore raise the ``TypeError``
    of that constructor at the moment the function is called:

    >>> raise_exception(ValueError, 'spam', a=1)()
    ... # doctest: +IGNORE_EXCEPTION_DETAIL
    Traceback (most recent call last):
        ...
    TypeError: ValueError() takes no keyword arguments

    Raises:
        TypeError: When ``exception_class`` is not a ``BaseException``
            subclass, by its real class. The message shows the value
            without running any code of it.
    """
    # The annotation is a promise of the caller, the check is for the rest.
    # The type of the value decides, not the `__class__` that it reports,
    # which `isinstance` would ask the value for.
    # `Any` instead of a cast, which would cost a call on every use.
    # The identity test answers the usual class, whose metaclass is `type`,
    # without a call, and a metaclass of its own still gets `issubclass`.
    candidate: typing.Any = exception_class
    if not (
        (type(candidate) is type or issubclass(type(candidate), type))
        and issubclass(candidate, BaseException)
    ):
        # Only this error needs `shown`, so the module of it is imported
        # here, not by every import of this module.
        from python_utils._shown import shown

        raise TypeError(
            'exception_class is not a BaseException subclass: '
            f'{shown(exception_class)}'
        )

    def raise_(*args_: typing.Any, **kwargs_: typing.Any) -> typing.Any:
        """Raise ``exception_class`` with the captured args."""
        raise exception_class(*args, **kwargs)

    return raise_


def reraise(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
    """
    Reraises the current exception.

    This function seems useless, but it can be useful when you need to pass
    a callable to another function that raises an exception.
    """
    raise
