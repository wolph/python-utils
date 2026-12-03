"""Replacements of ``datetime.date`` and ``datetime.datetime``, as freezegun
makes them.

``freezegun.freeze_time`` puts subclasses of the two classes in the
``datetime`` module whose own namespace holds no field. Their metaclass
answers ``isinstance`` and ``issubclass`` for the replaced class, which the
pure Python ``datetime`` of PyPy relies on, because its own methods look up
``datetime`` and ``date`` in the module and check their operands against
them. Without those hooks two plain datetimes do not even compare equal
there while the replacements are in place.
"""

import datetime
import typing


def classes(*, delegating: bool = False) -> tuple[typing.Any, typing.Any]:
    """Return a replacement of ``datetime.date`` and of ``datetime.datetime``.

    With ``delegating`` the datetime replacement has a ``__sub__`` of its
    own that delegates through ``super()``, which raises for a ``self``
    outside its hierarchy, such as a plain datetime.

    They are made by calling their metaclass, since a class statement makes
    the type checkers compare ``min`` and ``max`` of the two bases of the
    datetime replacement, which derives from the date one, as freezegun's
    ``FakeDatetime`` derives from ``FakeDate``.
    """
    real_date: type[datetime.date] = datetime.date
    real_datetime: type[datetime.datetime] = datetime.datetime

    class DateMeta(type):
        """Answer the checks for ``datetime.date``."""

        def __instancecheck__(cls, value: object) -> bool:
            """Tell an instance of the replaced class."""
            return isinstance(value, real_date)

        def __subclasscheck__(cls, subclass: type) -> bool:
            """Tell a subclass of the replaced class."""
            return issubclass(subclass, real_date)

    class DatetimeMeta(DateMeta):
        """Answer the checks for ``datetime.datetime``.

        It derives from ``DateMeta``, as the metaclass of the datetime
        replacement must for its date base.
        """

        def __instancecheck__(self, value: object) -> bool:
            """Tell an instance of the replaced class."""
            return isinstance(value, real_datetime)

        def __subclasscheck__(self, subclass: type) -> bool:
            """Tell a subclass of the replaced class."""
            return issubclass(subclass, real_datetime)

    def subtract(self: typing.Any, other: typing.Any) -> typing.Any:
        """Subtract through the base class, as a replacement can."""
        base: typing.Any = typing.cast(
            typing.Any, super(frozen_datetime, self)
        )
        return base.__sub__(other)

    namespace: dict[str, object] = {'__sub__': subtract} if delegating else {}
    frozen_date: typing.Any = DateMeta('FrozenDate', (real_date,), {})
    frozen_datetime: typing.Any = DatetimeMeta(
        'FrozenDatetime', (real_datetime, frozen_date), namespace
    )
    return frozen_date, frozen_datetime
