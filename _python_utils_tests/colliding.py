"""Class namespaces with a key that compares itself, for CVF-FINAL-01.

A lookup by name in a dict compares the name with every stored key of the
same hash. A key of a ``str`` subclass with the hash of that name answers
the comparison with its own ``__eq__``, which is code of the caller. Only
the namespace that a class was made with can hold such a key on CPython,
because ``setattr`` on a class stores the name as an exact ``str``. PyPy
stores an exact ``str`` there too, so on PyPy no key compares itself.
"""

import typing


class CollidingKey(str):
    """A name with the hash of another name, recording its comparisons.

    Making a class looks names up in its namespace, so a key only records
    once ``armed`` is set.
    """

    target: str
    calls: list[str]
    armed: bool

    def __hash__(self) -> int:
        """Return the hash of the name this key collides with."""
        return str.__hash__(self.target)

    def __eq__(self, other: object) -> bool:
        """Record the comparison once armed, and compare as text."""
        if self.armed:
            self.calls.append(f'__eq__ of {str.__str__(self)}')
        return str.__eq__(self, other) is True

    def __ne__(self, other: object) -> bool:
        """Record the comparison once armed, and compare as text."""
        return not self.__eq__(other)


def colliding_key(target: str, calls: list[str]) -> CollidingKey:
    """Return an unarmed key with the hash of ``target``."""
    key: CollidingKey = CollidingKey(f'colliding{target}')
    key.target = target
    key.calls = calls
    key.armed = False
    return key


def make_class(
    name: str,
    bases: tuple[type, ...],
    namespace: dict[str, object],
    target: str,
    calls: list[str],
    metaclass: type = type,
) -> typing.Any:
    """Make a class whose namespace holds a key colliding with ``target``.

    The key is armed once the class exists, so only the lookups made after
    that are recorded.
    """
    key: CollidingKey = colliding_key(target, calls)
    made: typing.Any = metaclass(name, bases, {**namespace, key: None})
    key.armed = True
    return made


def has_colliding_key(cls: type) -> bool:
    """Tell whether the namespace of ``cls`` kept a key that is no ``str``.

    The keys are read by iteration, which compares nothing.
    """
    return any(type(key) is not str for key in vars(cls))
