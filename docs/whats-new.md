# 🎉 What's new in 5.0

Version 5.0 makes the helpers stricter about the input they take and more
exact about the results they give. Calls that 4.2.2 accepted and then
answered wrongly, such as a batch size of `2.5` or an infinite bound in
`remap`, now raise a `ValueError` or `TypeError` where you make them. Calls
that 4.2.2 rejected with an `OverflowError`, such as `scale_1024` of
`float('inf')` or `remap` of an int beyond the float range, now return a
result. Code that passes ordinary values keeps working.
If you upgrade from 4.2, read the [upgrade guide](upgrading-5.0.md) for each
change with its 4.2.2 and 5.0 outcome and what to change in your code.

## Errors where the call is made

`batcher` and `abatcher` require a batch size that is a whole number of at
least 1, as 4.2.0 announced. The timeout generators, `abatcher`, `acount`,
`format_time` and the `sample` decorator check their arguments before they
start, so a negative interval, a nan timeout or a rate of `50` raises at
once instead of ignoring the batch size, never ending or letting every call
through. See the
[async guide](guide/async.md) and the [upgrade guide](upgrading-5.0.md).

## Exact conversions

`remap` returns the exact result where a float product or quotient leaves
the float range, and refuses nan and infinite bounds. `scale_1024` scales
negative numbers, infinity and ints beyond the float range. `to_int` and
`to_float` return the default when a regexp finds nothing, instead of
converting the whole input. See the
[conversions guide](guide/conversions-and-formatting.md).

## Time zones in `format_time`

`format_time` writes an aware `datetime` on its own wall clock, with its UTC
offset, where 4.2.2 converted it to the local time zone and dropped the
offset. Naive datetimes are truncated on the wall clock they show. See the
[upgrade guide](upgrading-5.0.md).

## Containers that cast on every read

A `LazyCastedDict` casts in every read, `pop`, `popitem`, `setdefault`, `in`
and comparisons included, and reads a stored `None` back as `None`. `copy()`
and `|` on a `CastedDict` or `LazyCastedDict` return the same class with the
same casts. Slicing a `SliceableDeque` takes time linear in its length and
keeps its `maxlen`. See the [containers guide](guide/containers.md).

## Loggers on the class

A `Logged` or `Logurud` class has its logger from the first use, so
`MyClass.info('x')` works before the first instance. `Logurud` translates the
`logging` arguments for `loguru`: `%` formatting, `extra=`, `exc_info=` and
numeric levels such as `logging.INFO`. See the [upgrade guide](upgrading-5.0.md).

## Terminal size with redirected output

`get_terminal_size` measures the terminal on standard input or standard error
when standard output is redirected, never returns a width or height below 1
and no longer imports `IPython`. See the
[upgrade guide](upgrading-5.0.md).

## Error messages that run none of your code

An error message writes the value it reports without calling its
`__repr__` or `__str__`, so a value whose `__repr__` raises no longer replaces
the error that was meant for you. See the
[conversions guide](guide/conversions-and-formatting.md).

## Earlier releases

The highlights of 4.0 are on [What's new in 4.0](whats-new-4.0.md). The
[changelog](https://github.com/WoLpH/python-utils/blob/develop/CHANGELOG.md)
lists every change of every release.
