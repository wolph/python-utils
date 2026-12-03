# ⚡ Async helpers

`python_utils` brings `itertools`-style ergonomics to `async for`, plus tools for
sampling and guarding slow async generators. Because of
[lazy imports](performance.md), `asyncio` is only imported once you actually
touch one of these helpers.

## `acount` — an async counter

The async twin of `itertools.count`, with an optional `step`, `delay` (seconds
between yields) and `stop` value:

```python
import asyncio
from python_utils import aio

async def main():
    async for i in aio.acount(stop=3):
        print(i)          # 0, 1, 2

asyncio.run(main())
```

An argument of a built-in number type, a subclass included, is read once, as
the plain value it stores, and the checks and the comparisons with `stop` use
that value.

A `step` of zero with a `stop` raises `ValueError` when the first value is
requested, as `range` does: `acount(0, 0, stop=3)` yielded `0` forever in
4.2.2. Without a `stop` a step of zero still yields `start` forever, as
`itertools.count` does.

When one of `start` and `step` is a float and the other is an int, a float or
a `Fraction`, the values after the first are computed as
`start + index * step` and rounded once, instead of adding the step again and
again. The first value is `start` as it was passed in, as for
`itertools.count`. So `acount(0, 0.1, stop=1.0)` yields ten values, the int
`0` and then `0.1` to `0.9`, where 4.2.2 yielded eleven and ended on
`0.9999999999999999`. A float next to a complex number, as in
`acount(0.5, 1j)`, still adds the step again and again. So does a number of a
class that is not built in, and an int or `Fraction` subclass with arithmetic
of its own: an int subclass whose `__add__` adds 100 more, started at 1 with a
step of `0.5`, yields `101.5` as its second value, as in 4.2.2. The arithmetic
that a float subclass defines does not keep it from the formula when the other
argument qualifies.

## `abatcher` — batch by size *or* time

`abatcher` wraps an async generator and yields lists of items. Give it a
`batch_size`, an `interval`, or both — it flushes on whichever is reached first.
That makes it ideal for chunking bursty producers without ever stalling a slow
loop.

Batch purely by size:

```python
import asyncio
from python_utils import aio, generators

async def main():
    async for batch in generators.abatcher(aio.acount(stop=10), batch_size=3):
        print(batch)      # [0, 1, 2], [3, 4, 5], [6, 7, 8], [9]

asyncio.run(main())
```

Batch by time interval instead (flush at least every ``interval`` seconds).
`interval` accepts a `datetime.timedelta` or a plain number of seconds:

```python
async for batch in generators.abatcher(source(), interval=0.1):
    ...                   # whatever accumulated in the last 100ms
```

After each yield the interval timer resets from the current time, so a slow,
blocking loop never causes a runaway burst. When the batcher is closed while an
item is still on its way, `abatcher` cancels that request and waits at most
five seconds for the source to take the cancellation. It is closed by
`aclose()`, by a cancellation while it iterates, or by its finalisation once
nothing refers to it. A `break` alone does not close a batcher that is still
referenced: it stays suspended, and a request that is still on its way keeps
running. Use
`contextlib.aclosing` when the cleanup has to happen at the end of the loop:

```python
import contextlib

async with contextlib.aclosing(generators.abatcher(source(), interval=0.1)) as batches:
    async for batch in batches:
        break             # closed as the block ends, a pending request cancelled
```

A `batch_size` has to equal an integer of at least 1, so `2`, `2.0` and
`Decimal(2)` are fine and `0`, `2.5` or `float('inf')` raise `ValueError`
when iteration begins. With an `interval`, `None` or a size below 1 means
that there is no size limit. A negative or nan `interval` raises
`ValueError` as well, and calling `abatcher` without a size and without an
interval does too. An `interval` of `None`, `0` or `timedelta(0)` means
no interval. Any other type than a `timedelta`, an int or a float raises
`TypeError`, also an empty one such as `''` or `Decimal(0)`. The size is read
once, as the number it stores, and that number is what the checks and the
batches use.

There's a synchronous counterpart too:

```python
from python_utils import generators

list(generators.batcher(range(9), 3))   # [[0, 1, 2], [3, 4, 5], [6, 7, 8]]
```

## `aio_timeout_generator` — sample a slow async source

The `async for` twin of {func}`~python_utils.time.timeout_generator`: walk an
async iterable until a timeout elapses, sleeping ``interval`` seconds between
items. The `interval` can grow each round (`interval_multiplier`) up to an
optional `maximum_interval`, giving you exponential backoff for free. The default
iterable is `acount`, so you get an async counter out of the box.

```python
import asyncio
from python_utils import time

async def main():
    # Yield roughly every 0.06s, for at most 0.1s total.
    async for i in time.aio_timeout_generator(timeout=0.1, interval=0.06):
        print(i)          # 0, 1, ...

asyncio.run(main())
```

Both generators check their arguments when the first item is requested. A
`timeout`, `interval` or `maximum_interval` that is nan, a negative `interval`
or `maximum_interval` and an `interval_multiplier` that is negative, nan or
infinite raise `ValueError`. The multiplier is converted to a float, so a
finite one that no float can hold, such as `Fraction(10**400)`, counts as
infinite. A multiplier that is not a real number, a complex one included,
raises `TypeError`. It is read once, as the value it stores, and every check
uses that value. A sleep of more than `2**31 - 1` seconds, which
a growing interval can reach, becomes a sleep until the `timeout`. Without a
finite `timeout` it raises `ValueError` when it is due. The sleep function is
never asked for more than `2**22` seconds, about 48 days, in one request: a
longer sleep is requested in consecutive pieces.

## `aio_generator_timeout_detector` — fail fast on a stalled generator

Wrap an async generator so that, if it goes quiet for longer than `timeout`
seconds (or exceeds `total_timeout` overall), you find out instead of hanging
forever. The `total_timeout` is checked between items, so it does not end a
read that never returns: only a finite `timeout` does that. By default the underlying `asyncio.TimeoutError` is re-raised; pass an
`on_timeout` callback to handle it your own way.
For both timeouts `None` and `0` mean that there is no such timeout, and nan
raises `ValueError`. Without a `timeout`, and with an infinite one, the
generator is awaited in the task of the consumer, so a `ContextVar` that it
sets is set for the consumer as well. On Python 3.12 and later the same
goes for a positive `timeout`: each item is read in the task of the
consumer under `asyncio.timeout`, as `asyncio.wait_for` did there, so a
`ContextVar` is shared and a generator that catches its cancellation keeps
the consumer waiting, as in 4.2.2. On every version the timeout starts once
`__anext__` of the generator has handed over its request, as it did with
`asyncio.wait_for`, so the time `__anext__` takes to make the request does
not count. On 3.10 and 3.11, and for a negative `timeout` on every
version, each item is read in a task of its own with a copy of the context, as the one of `asyncio.wait_for` was, and once the
timeout fires the detector waits at most five seconds for the generator to
take its cancellation. A negative `timeout` fires at once, unless the request
for the item is done already, as a done future or a task of an eager task
factory can be. A positive `timeout` shorter than one turn of the event loop
races with an item that arrives in that same turn: which of the two comes
first depends on the order in which the loop runs its timer and the
callbacks of the item, as it did with `asyncio.wait_for` in 4.2.2, so give
such a short timeout some room if the outcome matters.

```python
from python_utils import time

async def slow_source(): ...

guarded = time.aio_generator_timeout_detector(slow_source(), timeout=5)

# Or as a decorator:
@time.aio_generator_timeout_detector_decorator(timeout=5)
async def producer(): ...
```

See the {doc}`API reference <../python_utils>` for the full signatures.
