"""Set the int string limit of CPython for a test, where the limit exists.

``sys.get_int_max_str_digits`` and ``sys.set_int_max_str_digits`` exist from
CPython 3.10.7 on. An interpreter without them has no limit at all, so every
int can be written there.
"""

import collections.abc
import contextlib
import sys

import pytest

#: The limit that CPython has unless it was changed.
DEFAULT_LIMIT: int = 4300


@contextlib.contextmanager
def int_digit_limit(
    limit: int,
) -> collections.abc.Generator[bool, None, None]:
    """Run a block with the int string limit set to ``limit``.

    Yields whether the limit is in force, so whether an int of more than
    ``limit`` digits cannot be written. ``0`` means no limit, which is also
    what an interpreter without the setting has. The setting from before is
    restored afterwards.
    """
    getter: collections.abc.Callable[[], int] | None = getattr(
        sys, 'get_int_max_str_digits', None
    )
    setter: collections.abc.Callable[[int], None] | None = getattr(
        sys, 'set_int_max_str_digits', None
    )
    if getter is None or setter is None:
        yield False
        return

    before: int = getter()
    setter(limit)
    try:
        yield limit > 0
    finally:
        setter(before)


#: The two settings that the tests of messages run with: the default limit
#: and none, the latter being what an interpreter without the setting has.
LIMITS: tuple[int, ...] = (DEFAULT_LIMIT, 0)
LIMIT_IDS: tuple[str, ...] = ('limit', 'no limit')


def without_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the setting from ``sys``, as on CPython 3.10.6 and older."""
    monkeypatch.delattr(sys, 'get_int_max_str_digits', raising=False)
    monkeypatch.delattr(sys, 'set_int_max_str_digits', raising=False)
