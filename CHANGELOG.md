# Changelog

## Unreleased

- Keep finite results in `remap` when an intermediate float product overflows
  or rounds to zero, contributed by @fbirds5230 in PR #81. Mapping `1e200` or
  `1e-200` from a range back to itself now returns the original value instead
  of infinity or zero, and `remap(1e-200, 0.0, 1e-200, 1e-200, 2e-200)`
  returns `2e-200` where 4.2.2 returned `new_min`. Code that checked for an
  `inf` result to detect overflow needs to check the inputs instead. Those
  inputs are computed with `fractions.Fraction`, which `remap` imports on the
  first such call. Ordinary float rounding, integer floor division and
  Decimal arithmetic are unchanged.

### Special values in logger, terminal, import and exceptions

- Raise the `TypeError` of the built-in type when a class that combines
  `Logged` or `Logurud` with `int`, `float`, `str`, `bytes` or `tuple` gets
  a value that the type rejects (S1). With `class NI(Logged, int)` and
  `class NT(Logged, tuple)`, `NI([1])` and `NI(None)` returned `0` in 4.2.2
  and `NT(5)` returned `()`. They now raise `TypeError`, as `int([1])` and
  `tuple(5)` do. The same holds under a class with an `__init__` of its
  own: with `__init__(self, value)` in the body of `NI`, `NI(None)` and
  `NI([1])` returned `0` in 4.2.2 and raise `TypeError` now. A native
  allocator such as `int.__new__`, `float.__new__`, `str.__new__` or
  `tuple.__new__` rejects a value and an argument that is too many in the
  same way, so arguments that only `__init__` takes now raise its
  `TypeError` as well: with `__init__(self, value=0, name='spam')` in the
  body of `NI`, `NI(5, 'eggs')` returned `0` with the name `'eggs'` in
  4.2.2 and raises `TypeError` now. The constructor arguments are only
  left out of a second `__new__` call when they can belong to an
  `__init__`: the class has an `__init__` written in Python, the
  `__new__` is written in Python, also behind `functools.partial`, and it
  does not bind them. `object.__new__` never gets them, as before. A
  `TypeError` raised inside a `__new__` that took the arguments now
  propagates, where 4.2.2 called that `__new__` again without them. The
  two are told apart by the error itself: Python raises it at the call
  when the arguments do not fit the parameters, so its traceback has no
  frame below the caller, and an error from the body has one. An
  allocator behind `functools.partial` that raises from its body, and
  `int.__new__` running an `__int__` method that raises `TypeError`, now
  propagate the error, where 4.2.2 called them again without arguments
  and returned an instance with the default value, such as `0`. What
  `inspect.signature` reports is not used, so a `__new__` under
  `functools.wraps` or with a `__signature__` of its own is judged by the
  parameters it really has. `LoggedInt(5)`, `LoggedInt('7', base=8)` and a
  base `__new__` written in Python without parameters under a class with
  its own `__init__` keep their results. An object whose class has a
  `__call__` written in Python counts as written in Python, as a `__new__`
  and as an `__init__` (PR4-R8-01): with
  `__new__ = staticmethod(Allocator())` in a base, where
  `Allocator.__call__(self, cls)` returns `object.__new__(cls)`, and
  `__init__(self, value)` in the class, `Child(5)` creates the instance as
  in 4.2.2, where the branch raised `TypeError` before. The types of the
  objects decide, read through their own descriptors, so an object that
  only claims `functools.partial` or `staticmethod` as its `__class__`, or
  reports a `__code__`, counts by what calling it runs (PR4-R9-7). Such an
  object that runs `object.__new__` raises its `TypeError` like any native
  allocator, where 4.2.2 called it again without the value and created the
  instance. The traceback of the `TypeError` is read first, so an error
  from the body of the allocator is passed on before anything else is
  looked at, and when the `__init__` of the class cannot be read the
  `TypeError` is passed on as well, not the error of that lookup
  (PR85-R9-ALLOCATOR).
- Give every `Logged` class the logger of its own name from the first use on
  (S14). With `class A(Logged)` and `class B(A)`, `A.info('x')` before any
  instance raised `AttributeError` in 4.2.2, and after `A()` the name of
  `B.logger` was `'__main__.A'` until `B()` ran. `A.info('x')` now logs, and
  `B.logger.name` is `'__main__.B'` at every moment. The logger is created
  on the first read of `logger` on the class or at the first instance,
  never when the class is defined, so a later `logging.config.dictConfig`
  still finds no logger to disable. The name stays the identity of the
  logger, because logging configuration refers to it: two classes with the
  same module and name share one logger, its level and its handlers, also
  when one is a subclass of the other such as
  `type(A.__name__, (A,), {'__module__': A.__module__})`. In 4.2.2 they
  shared it as well once both had an instance. A `logger` that
  is assigned in a class body or on a class now wins for that class and
  its subclasses before and after instantiation: with `logger = custom` in
  the body of `Parent` and `class Child(Parent)`, `Child.logger` after
  `Child()` was a new logger named after `Child` in 4.2.2 and is `custom`
  now. The same goes for a mixin listed after `Logged`: with
  `logger = custom` in the body of `Configured` and
  `class Child(Logged, Configured)`, `Child.logger` was `custom` until
  `Child()` and a new logger named after `Child` from then on in 4.2.2,
  and is `custom` at every moment now. The default lookup comes before
  such a mixin in `__mro__`, so it looks the later classes up first, and
  creates no default logger when one of them has a `logger`. A logger
  assigned to `Logged` itself and deleted again brings the
  default loggers back: after `Logged.logger = custom` and
  `del Logged.logger`, every subclass without a logger of its own gets its
  default logger and can be instantiated, as 4.2.2 gave it one at every
  instance. The default comes from a private class after `LoggerBase` in
  the bases of `Logged` and `Logurud`, which `__bases__` and `__mro__` show.
  The test
  `test_subclass_inherits_class_body_logger` pinned the 4.2.2 outcome and
  changes with it. `Logurud` follows the same rules, so `MyClass.info('x')`
  works before `MyClass()`, where 4.2.2 raised `AttributeError`. A class
  that inherits both `Logged` and `Logurud` takes its default logger and
  its log methods from the one that comes last in `__mro__`, as 4.2.2,
  where that constructor assigned its logger last: `loguru` for
  `class Both(Logged, Logurud)` and `logging` for
  `class Both(Logurud, Logged)`, now also before the first instance
  (PR85-R10-LOGGER-01). The methods taken that way are found by the type
  of each attribute of the mixin, never by the `__class__` it reports
  (R13-C). A class for which that hook does not run, because a base
  before the mixins has an `__init_subclass__` that skips `super()`, is
  resolved the same way from its own `__mro__` on first use, keeping
  what was assigned to it (PR85-R13-LOGGER-INIT-SUBCLASS). A log method that such a class defines itself and
  that calls `super()` reaches the `Logurud` method first, which hands the
  call on to the next class after `Logurud` in the MRO when `Logged` comes
  last, so it logs through `logging` as in 4.2.2 (PR85-R11-LOGGER-SUPER).
  An override of a class in between, such as `Intermediate(Logged)` in
  `class Both(Logurud, Intermediate)`, runs as it did in 4.2.2
  (PR85-R12-LOGGER-MRO). It gets the arguments of the caller as they are,
  a message by keyword included, because the lookup of the `Logurud`
  method returns the method of the next class before any argument is
  bound (PR85-R13-LOGGER-KEYWORD-MESSAGE). An override after `Logurud`
  on a class that logs through `loguru`, such as `Intermediate(LoggerBase)`
  in `class Both(Logurud, Intermediate)`, runs as it did in 4.2.2 as well.
  `LoggerBase` then translates the call for `loguru` once, and the record
  names the override (PR85-R14-LOGGER-COOPERATIVE). The type
  checkers accept the call on the class as well: `wraps_classmethod` now
  returns a type that binds `cls` on the class and on an instance, where
  basedpyright reported `Argument missing for parameter "msg"` for
  `A.info('x')`.
- Never hand the root logger to a `Logged` class (S15).
  `type(' ', (Logged,), {'__module__': ''})()` logged to the root logger in
  4.2.2, because `logging.getLogger` returns it for an empty name and for
  the name `'root'`, and a class with `__module__ = None` raised
  `AttributeError`. Such a name now becomes
  `'python_utils.logged.<qualname>'`, with `'unnamed'` for an empty
  qualified name, and the parts of the name go through `str()`, so the
  class with `__module__ = None` gets the logger `'None.<name>'`.
- Translate the `logging` arguments of the `Logurud` log methods for
  `loguru` instead of dropping them (S16). With `l` an instance of a
  `Logurud` class:
  - `l.info('pct %s', 5)` logged `'pct %s'` in 4.2.2 and logs `'pct 5'`
    now. A message without a `{` that comes with positional arguments is
    formatted with `%` under the rule of `logging`, so a single non-empty
    mapping is the operand itself and `l.info('%(id)s', {'id': 5})` logs
    `'5'`. Arguments that do not fit such a message raise the `TypeError`
    of the `%` operator, where 4.2.2 ignored them: `l.info('spam', 5)`
    logged `'spam'`. A message with a `{` is still formatted by `loguru`,
    so `l.info('{}', 5)` logs `'5'` as before, also when it contains a `%`.
    A call without positional arguments is logged as written, and a
    message that is not a string goes to `loguru` as the object it is, as
    before. A message object that comes with positional arguments raised
    the `ValueError` of `loguru` in 4.2.2, which cannot format an object,
    and is now formatted under the same two rules from its `str()`. The
    type of the message decides and a string is looked at by its stored
    text, so an object that only claims `str` as its `__class__` is such a
    message object, and the `__contains__` of a `str` subclass does not
    run. The `%` or `str.format` of a `str` subclass formats that stored
    text as well, never its `__str__`, so a subclass that stores
    `'value: %s'` and whose `__str__` gives `'{} {}'` logs `'value: 1'`
    for one argument (PR85-R10-LOGGER-02). A brace message of a `str`
    subclass in a call with `extra` or `exc_info` reaches `loguru` as a
    plain copy of its stored text, so its own `format` does not run, where
    4.2.2 and the forwarded calls without those hand `loguru` the subclass
    itself (PR85-R11-LOGGER-BRACE). What
    the log method formats itself is converted with `str()` once, and
    formatted, only when `loguru` emits the record: with
    every sink at `INFO`, `l.debug('%s', value)` does not call
    `value.__str__`, and `l.debug('spam', 5)` raises nothing. That holds
    for a call that `loguru` rejects before it builds the record: below
    the level of every sink, from a disabled module or without a sink. The
    `filter` of a sink runs after the message has been formatted, so with
    one sink at `DEBUG` whose filter rejects every record,
    `l.debug('%d', 'bad')` still raises the `TypeError` of `%`. The text
    reaches `loguru` as the one lazy argument of the message `'{}'`, so
    `record['template']` is `'{}'` for `l.info('pct %s', 5)`, where 4.2.2
    had `'pct %s'`. A sink filter or patcher that reads the template sees
    the message as written for every other call, as in 4.2.2.
  - `l.info('{', extra={'a': 1})` raised `ValueError` in 4.2.2 and logs
    `'{'` now, because `extra` no longer reaches `loguru` as a keyword
    argument.
  - `l.info('x', extra={'a': 1})` gave the record the extra
    `{'extra': {'a': 1}}` in 4.2.2 and gives it `{'a': 1}` now, through
    `bind(**extra)`. Code that read `record['extra']['extra']` needs to
    read `record['extra']`. An empty `extra` adds nothing, where 4.2.2
    added `{'extra': {}}`. The test `test_logurud_keeps_explicit_extra`
    pinned the nested form and changes with it. Because the values are
    bound, a patcher of the core or of a class-body logger sees every one
    of them and can redact it. A key of a `str` subclass is bound by the
    text it stores, so the record holds a plain `str` key and the check
    below holds for a key whose `__hash__` or `__eq__` lies. The one key that `bind` cannot take,
    `'_Logger__self'`, the name of its own first parameter after name
    mangling, is rejected: `l.info('x', extra={'_Logger__self': 1})` gave
    the record the extra `{'extra': {'_Logger__self': 1}}` in 4.2.2 and
    raises `TypeError` naming the key now, before anything is logged. The
    key is written by `str` itself, never by the `__repr__` of a `str`
    subclass. Only the parameters that a keyword can reach are reserved
    (PR4-R8-02): a class-body logger that wraps `loguru` with
    `bind(self, /, **values)` binds `extra={'self': 1}`, where the branch
    rejected the key `'self'`. Those parameters are read only from a
    `bind` that is a Python function or a bound method of one by its type,
    so a `bind` that only claims to be a method reserves nothing
    (PR4-R9-8). An `extra` that is not a mapping, or a key of it that is
    not a `str`, raises `TypeError` naming it before anything is logged
    (PR4-R9-1): `extra=[('a', 1)]` and `extra={1: 2}` gave the record the
    extra `{'extra': [('a', 1)]}` and `{'extra': {1: 2}}` in 4.2.2. That
    holds for a false `extra` such as `[]` too, and a mapping counts by its
    entries, which are read once, so one whose `__bool__` is false keeps
    its fields and an empty one is no `extra` (PR85-R9-EXTRA).
  - `l.info('x', exc_info=True)` logged no traceback in 4.2.2 and attaches
    the active exception now, through `opt(exception=...)`.
    `l.exception('x', exc_info=False)` and `l.exception('x', exc_info=None)`
    attached the exception in 4.2.2 and leave it out now. With
    `logger = loguru.logger.opt(exception=True, depth=1)` in the class
    body, `l.info('x', exc_info=False)` attached the active exception in
    4.2.2 and leaves it out now, with or without an `extra`. Without
    `exc_info` or with `exc_info=None` such a logger still attaches it.
  - `l.log(logging.INFO, 'x')` had the level name `'Level 20'` in 4.2.2 and
    has `'INFO'` now. The same goes for `DEBUG`, `WARNING`, `ERROR` and
    `CRITICAL`. Other numbers keep their anonymous `loguru` level, and the
    name of a level is passed on as before. A level of an `int` or `str`
    subclass counts by the value it stores, where 4.2.2 let `loguru` look
    it up through the `__hash__` and `__eq__` of the subclass, which could
    find another level. A level that is not an `int` or a `str` now raises
    `TypeError` before `loguru` is called.
    `l.log(20.0, 'x')` was passed on in 4.2.2, where `loguru` raised its
    own `TypeError` for it until level 20 had been logged once and logged
    the record under `'Level 20'` from then on, and did nothing at all
    without a sink. The message shows the level without running any code
    of it: `[10**5000]`, beyond the digit limit of CPython, is
    `[<int of 16610 bits>]` and an object of another class is
    `<Name object>`, so the error stays the `TypeError` about the level.
  - `stack_info` and `stacklevel` are still ignored, which the class
    docstring states.
  - A call that needs none of these translations goes to the logger of
    the class exactly as it did in 4.2.2: a message without positional
    arguments or a string with a `{` in it, with `exc_info` left out or
    `None` and without `extra`, and `l.exception('x')` with its default
    `exc_info`. A `loguru` logger from
    the class body keeps every `opt()` option for those calls, so with
    `logger = loguru.logger.opt(record=True, depth=1)` in the class body,
    `l.info('{record[level].name}')` logs `'INFO'`. The log method is one
    frame between the caller and `loguru`: a class-body logger without
    `opt(depth=1)` names the log method in those records, as it did for a
    call on the class in 4.2.2, now with the module `python_utils.loguru`
    where it was `python_utils.logger`. The translated calls (`%`
    formatting, an `exc_info` other than `None`, an `extra`) go through
    `opt()` with the options of the log method. They name the caller, and
    of a class-body logger they keep the bound values and the patchers, not
    its other `opt()` options.
  - A subclass that overrides `_log_kwargs` still sends its keywords to
    `loguru` with every call, as in 4.2.2, ordinary and translated calls
    alike, and `loguru` adds them to the extra of the record. With an
    override that returns `{'tenant': 'a'}`, `l.info('pct %s', 5)` logged
    `'pct %s'` with the extra `{'tenant': 'a'}` in 4.2.2 and logs `'pct 5'`
    with that extra now, and `l.info('x', extra={'b': 1})` gave the extra
    `{'tenant': 'a'}` and gives `{'b': 1, 'tenant': 'a'}` now, because the
    `exc_info` and `extra` of the caller are translated as above. The
    `_log_kwargs` of `Logurud` itself returned `{'extra': extra}` for an
    `extra` in 4.2.2 and returns `{}` now, so an override that adds to
    the keywords of its parent no longer nests the `extra` of the caller.
    The keywords also fill the fields of a message object with positional
    arguments whose text has a `{` in it: `l.info(Text('{tenant} {}'), 1)`,
    with a `Text` whose `str()` is that text, raised `loguru`'s
    `ValueError` in 4.2.2, as every message object with arguments did, and
    logs `'a 1'` now, as the string `'{tenant} {}'` does. A translated
    call goes to the `loguru` method of its own level, `error` for
    `l.exception`, as every call of these methods did in 4.2.2, and only
    `l.log` goes to the generic `log` of `loguru`. So a keyword named like
    the level parameter of that generic method, `_Logger__level`, reaches
    the extra of `l.info('x', exc_info=False)` as it did in 4.2.2.
- Reject a class that cannot be raised in `raise_exception` (S20).
  `raise_exception(int, 5)` returned a callable in 4.2.2 that raised
  `TypeError: exceptions must derive from BaseException` when it fired. The
  call itself now raises `TypeError`, because the class must be a
  `BaseException` subclass. The message shows the value without running
  any code of it, `10**5000` beyond the digit limit of CPython by its
  size and an object of another class by its type, so the error stays
  this `TypeError`. The
  arguments are still not checked early,
  since that would run the constructor of the exception one extra time:
  `raise_exception(ValueError, 'spam', a=1)` keeps returning a callable
  that raises the `TypeError` of `ValueError` when it fires, which the
  docstring now states.
- Raise the documented kind of error for three odd calls of `import_global`
  (S18). `import_global('.x', None, ImportError, {}, {})`, a relative name
  in a scope that names no package, spec or module, raised `KeyError` in
  4.2.2 and now gives the `ImportError` that `exceptions=ImportError`
  catches. A relative name in a scope that is no `dict` still raises the
  `TypeError: globals must be a dict` of 4.2.2 (PR4-R9-10).
  `import_global(None)` raised `AttributeError` and now raises
  `TypeError`, as every name that is not a string does. A `level` above
  `2**31 - 1`, such as `sys.maxsize`, raised `OverflowError` and now raises
  `ValueError`. The same goes for such a level next to a relative name,
  where the leading dots replace the level and 4.2.2 imported the name:
  `import_global('.formatters', level=2**31)` raises `ValueError`. So
  does `import_global('os', level=10**5000)`, whose message gives the
  level as `<int of 16610 bits>`, because CPython writes no int of more
  than 4,300 digits by default. A level of an `int` subclass is used by
  the number it stores, so the limit holds for a subclass whose `>` says
  otherwise, which 4.2.2 asked in `max(level, 0)`. In the same way a
  name, a requested name and the `__package__`, `__spec__.parent` or
  `__name__` of the scope that is a `str` subclass count by the text they
  store when `import_global` resolves the package: 4.2.2 called the
  `split` of a name, so one whose `split` lies imported another module.
  The import system itself still compares `__package__` with
  `__spec__.parent`, and does so for a `str` subclass parent through the
  `__eq__` or `__ne__` of that subclass, as in 4.2.2
  (PR85-R11-IMPORT-PARENT). A requested name that only claims `str` as its
  `__class__` is skipped like any other name that is not a string, where
  4.2.2 passed it to `getattr`, which raised `TypeError`. The names of
  `modules` and `__all__` are copied to their stored text before they are
  hashed or compared, so `import_global('os', [Name('sep')])` with
  `class Name(str): __hash__ = None` imports `sep`, where 4.2.2 raised
  `TypeError` from `set(modules)`, and no `__hash__` or `__eq__` of such
  a name runs (PR85-R10-IMPORT-01). The names that `dir()` lists are
  compared as in 4.2.2: `dir()` sorts what a `__dir__` of the module
  returns before `import_global` sees it, so the `__lt__` of a `str`
  subclass among them runs and its error propagates (PR85-R11-IMPORT-DIR).
  The namespace of a plain module is read without `dir()` only when every
  key is a plain `str`, so a namespace with an `int` key or a `str`
  subclass key raises from the sort of `dir()` before anything is
  imported, as in 4.2.2 (PR85-R12-IMPORT-DIR-FASTPATH). An entry that is no string is
  hashed and skipped as in 4.2.2, so `import_global('os', ['sep', ['x']])`
  raises the `TypeError` of the list, as it did there. A
  scope that is
  a `dict` subclass is read for a relative import with the methods of
  `dict`, as `__import__` reads it, so none of the subclass runs
  (PR4-R9-12). The message of the
  `TypeError` for a name or a level shows it without running any code of
  it. A
  `level` that is not an `int` raises `TypeError` for a name without
  leading dots, whatever its value and the scope of the call are, as it
  did in 4.2.2 for every such level but a negative one:
  `import_global('os', level=-1.5)` imported `os` in 4.2.2 and raises
  `TypeError` now. A requested name that the module does not export is
  still skipped without an error, which the docstring now states. So is a
  name that `dir()` of the module lists but its lookup raises
  `AttributeError` for (PR4-R8-04), where 4.2.2 passed that
  `AttributeError` on. Any other error of such a lookup is still passed
  on, and so is every error of writing a name to the scope, such as the
  `AttributeError` of a read-only scope (PR85-R9-IMPORT-WRITE). For a
  name that `dir()` of the module lists, 4.2.2 passed that error on as
  well. For a name that the module only exports lazily, through `__all__`
  and a module `__getattr__`, 4.2.2 caught every error of the write
  together with the lookup and skipped the name: a scope that refused the
  write with `AttributeError` or `RuntimeError` got nothing and
  `import_global` returned as if the import had worked. That error is
  passed on now (PR85-R15-LAZY-WRITE-CHANGELOG).
- Show the value in the error messages of `raise_exception`,
  `import_global` and `Logurud.log` without running code of the caller
  (R9-ERROR-01). The messages are new in 5.0. A `__repr__`, a
  `__getattribute__` or a property of a metaclass of the value is never
  called, so its error cannot replace the one that is reported: a number,
  a text or a `bytes` value is written by its builtin type, a `Decimal`, a
  `Fraction` and a `datetime` value from what it stores, a class as
  `<class 'module.Name'>`, a list, tuple or dict item by item up to two
  levels, eight items and 200 characters, and every other object as
  `<Name object>`. A `Fraction` is recognised by the slots `_numerator`
  and `_denominator` of a class in a module named `fractions`, of any
  load of that module, so whether `sys.modules['fractions']` holds the
  same class does not matter (R13-B). Only as much of a long text, `bytes` value or int is
  written as the label shows, an int with more than 4300 digits is
  `<int of N bits>` even when `sys.set_int_max_str_digits(0)` lifted the
  limit, and once the 200 characters are used up nothing more is read
  (PR85-R9-LABEL-BUDGET). The same holds for the name of a class, of its
  module, of a `datetime` or `bytearray` subclass, of an attached
  `tzinfo` class and of a `datetime.timezone`, which are cut to the room
  that is left, and a `Decimal` whose digits may not fit in the label is
  `<Decimal object>`. The fields of a `datetime` value are copied as
  plain ints, so the `__bool__` of a fold that PyPy stores as an int
  subclass is never called (PR4-R9-ERROR-05). The size of an int, of
  each part of a `Fraction` and of an `import_global` level is read with
  `int.bit_length` or compared through `int` itself before the number is
  copied, so an int too large to show or a level beyond the limit is
  never copied (PR4-R9-ERROR-06). A `Decimal` of the module written in
  Python, as on PyPy, is written only when its sign, digits, exponent and
  special flag hold the exact types and values that the module stores
  itself, so the int subclass exponent that `Decimal((0, (1,), e))` keeps
  as given never runs its `__add__`, and any other one is
  `<Decimal object>` (PR85-R10-DECIMAL-01). The label is written from
  those four fields by the rule of `Decimal.__str__` with the capital `E`
  of the default context, so no method of the `Decimal` runs and no
  context is read or made. It is written only for an `int` sign and
  exponent, `str` digits and a `bool` flag, and an exponent of at most
  six digits, so a `bool` sign or exponent, which that constructor keeps
  as well, and `Decimal('1E+1000000')` are `<Decimal object>` (R13-A). The type of a name or a
  level is checked by its real class, so an object whose `__class__`
  attribute claims `str` or `int` is rejected like any other object of
  its class. A plain `ImportError`
  of a multi-dot `import_global` name is raised again as
  `ModuleNotFoundError` with the stored message of the error, never its
  own `__str__`. Whether it is plain is decided by its type, so an
  `ImportError` that claims `ModuleNotFoundError` as its `__class__` is
  raised again as well (PR4-R9-9), where 4.2.2 passed it on as it was.
- Measure the terminal on standard input or standard error in
  `get_terminal_size` when standard output is redirected (S5). For
  `prog > file` or `prog 2>&1 | tee` in a terminal of 132 by 50, 4.2.2
  returned the default `(79, 24)` and the result is `(131, 50)` now: the
  real size minus one column, as for a terminal on standard output. When
  no stream is a terminal, the controlling terminal is measured. The
  size that the optional `blessings` library or `tput` reports is
  returned as it is, as in 4.2.2: `blessings` reporting `(100, 40)` gives
  `(100, 40)`, without a column taken off or `COLUMNS` and `LINES` put in
  its place, since both read those variables themselves
  (PR85-R10-DOCS-01). `COLUMNS`
  and `LINES` replace the dimension they give, so `COLUMNS=100` with a
  redirected standard output gives `(99, 50)` in that terminal, where
  4.2.2 gave `(99, 24)`. Without any terminal the result stays `(79, 24)`,
  and `tput` is only asked on a platform without the window size ioctl
  when standard input, output or error is a terminal or the `TERM`
  environment variable is set and not empty, because it prints the columns
  of a terminfo entry otherwise. `TERM` counts for a Windows Python in a
  Cygwin or mintty terminal, whose standard streams can be pipes. A
  process on such a platform with neither a terminal nor `TERM` gets
  `(79, 24)` without a `tput` call. Each `tput` call gets one second to
  answer. After that it is killed, waited for with the same limit, and
  counts as no answer, where 4.2.2 waited for it without a limit. So is a
  `tput` whose wait is interrupted, by a `KeyboardInterrupt` for one,
  before the interruption is passed on, and a kill that fails does not
  replace the error of the wait (PR85-R9-PIPE-INTERRUPT). Neither does
  an error of the cleanup after the wait, such as the `OSError` of the
  `os.dup` that writes the end token on a shared pipe when the descriptor
  table is full: the reader is finished and the write end closed each on
  its own, and such an error is raised only when the call would
  otherwise have succeeded (PR85-R10-PIPE-01). The token then never
  reaches the pipe, so where a selector can wait for a pipe, the thread
  that reads it waits in steps of a tenth of a second and stops once the
  parent gives the pipe up, which it does at once when `os.dup` fails,
  closing its end, also while a process that `tput` left behind holds the pipe open
  (PR85-R11-PIPE-ABANDON). On Windows, where no selector can wait for a
  pipe, that thread and its end of the pipe stay until such a process
  closes the pipe or ends. Elsewhere the parent signals the end of
  `tput` with a byte on a control pipe of the reader before it closes
  it, so a process that `tput` forked without `exec`, and that holds
  copies of both write ends, no longer costs the answer, and a reader
  that no signal reaches stops in the same steps once the parent gives
  it up (PR85-R12-PIPE-FORK). Its
  output goes to a pipe that a thread reads, and standard input and error
  to `os.devnull`. 4.2.2 read its pipes until their end, so a `tput` that
  leaves a process behind with those pipes open, such as `sleep 5 &` in a
  wrapper script, kept 4.2.2 waiting for that process. The parent now
  ends the reading itself once `tput` has ended, and the answer counts at
  once. The answer counts only when `tput` ends with status 0 and prints
  at most 64 bytes: a wrapper that printed `132` and exited with status 1
  gave `(132, 132)` from the `tput` lookup in 4.2.2, and so did one that
  printed `132` followed by a million spaces, after reading all of them.
  Both now count as no answer. No more than 64 bytes are kept and the
  rest is read and dropped, and a `tput` that prints more is killed at
  once: a wrapper that printed 50 MB and then slept kept 4.2.2 reading
  until it ended, and is stopped after the first bytes now, with no file
  in between that it could fill. The limit holds to the byte
  (R9-PIPE-01): the end of the reading is signalled through a pipe of its
  own, so a `tput` that prints 65 bytes and waits is killed at once, and
  the output that `tput` wrote before it ended is read without waiting
  for a descendant. On Windows, which cannot wait for two pipes, the
  signal is a token in the output pipe and the check lags by 15 bytes at
  most. One deadline of one second covers the signal and the wait for
  the reader.
  4.2.2 started `tput` by its bare name, which Windows looks up in the
  working directory before `PATH`, as an empty, `.` or relative entry of
  `PATH` does on any platform: with `PATH=.:/usr/bin` and a `tput` in the
  working directory that printed `777`, the `tput` lookup gave
  `(777, 777)`. `tput` is now started by its absolute path, found in the
  absolute directories of `PATH` only (with the extensions of `PATHEXT` on
  Windows), and without one the size is the default. An entry of
  `PATHEXT` counts only as a bare extension, a `.` and more characters
  without a separator, a drive marker or `..`, and the file must lie
  directly in the directory that is searched (R9-SECURITY-01), so
  `PATHEXT=\..\Temp\evil.EXE` cannot lead out of a `PATH` directory.
  The window size of a redirected
  terminal is read as the unsigned numbers it consists of, so a terminal
  of 40,000 columns by 50 rows on standard error gives `(39999, 50)`.
- Stop importing `IPython` in `get_terminal_size`. 4.2.2 imported it on
  every call to look for a notebook, which loaded `IPython` on the first
  call wherever it was installed and cost a failed import on every call
  where it was not. A notebook has imported `IPython` already, so only a
  loaded `IPython` is asked now, with the same answer. Without `IPython`
  loaded, a call with `COLUMNS` and `LINES` set took 11 microseconds with
  4.2.2 on CPython 3.13 and takes 1.1 now, on the machine it was measured
  on.
- Never return a width or height of zero or less from `get_terminal_size`
  (S6). With `COLUMNS=1 LINES=24` the result was `(0, 24)` in 4.2.2 and is
  `(1, 24)` now, because the last column is only taken off when the width
  is above 1. A size from any source now counts only when both numbers are
  positive. The branch that reads `COLUMNS` and `LINES` itself returned
  `(-5, -5)` for `COLUMNS=-5 LINES=-5` when `shutil` failed, and such
  values now give `(79, 24)` when no terminal is attached. The ioctl probe
  checks every file descriptor on its own, so a terminal without a window
  size on standard input, which answers `(0, 0)`, no longer hides a sized
  terminal on standard error. A terminal on standard output that reports
  one number and a zero, such as 100 columns and 0 rows, is skipped as a
  whole: with a terminal of 132 by 50 on standard error the result is
  `(131, 50)`, and `(79, 24)` without one, where 4.2.2 returned `(99, 24)`.
  The same holds when `COLUMNS` or `LINES` gives the other number, so
  `LINES=30` on that terminal gives `(79, 30)` where 4.2.2 gave `(99, 30)`.
- Count the last column and row of the Windows console window (W1). The
  Windows branch of `get_terminal_size` computed `right - left` and
  `bottom - top` from window coordinates that are both inclusive, so a
  window of 80 by 25 came out as `(79, 24)`. It now computes
  `right - left + 1` and `bottom - top + 1`. When standard error is not a
  console either, the branch now opens `CONOUT$`, the screen buffer of the
  console that the process is attached to, measures its window and closes
  the handle again. `prog > out.txt 2> err.txt` in a console of 120 by 30
  gave `(79, 24)` in 4.2.2, since a Windows installation has no `tput` to
  ask, and gives `(119, 30)` now. A process without a console still gets
  the default. This branch is tested with a stubbed console buffer and was
  not run on Windows.
- Raise `ImportError` in `import_global` for a dotted name that does not
  end at a module (S17). `import_global('collections.OrderedDict')` copied
  12 method names of the class, such as `clear` and `copy`, into the global
  scope in 4.2.2, and `import_global('os.path.join')` did nothing without
  an error. Both now raise `ImportError` saying that the target is not a
  module, which `exceptions=ImportError` catches like any other. The type
  of the target decides, not the class it reports: an attribute that holds
  `unittest.mock.Mock(spec=types.ModuleType)` had its public methods, such
  as `assert_called`, copied into the scope in 4.2.2 and now raises the
  same `ImportError`. An object of another type still counts as a module when `sys.modules` holds it
  under the name that is imported, as it does for a module that replaced
  itself. The same object reached through another name is an attribute and
  raises the `ImportError`. The same rules decide whether a step of a
  dotted name can lead to a submodule: `import_global('pkg.fake.nope')`
  with `fake` such a `Mock` raised the `AttributeError` of the `Mock`,
  which has no `__name__`, past `exceptions=ImportError` in 4.2.2, and
  raises `ImportError` now. A submodule of an object that `sys.modules`
  holds under the name that led to it is imported under that name, so
  `import_global('pkg.fake.child')` imports `pkg.fake.child` once
  `sys.modules` holds such a `Mock` as `pkg.fake`, where 4.2.2 raised the
  same `AttributeError`. For a relative name, the package of the scope
  is read once, before the import, by the rule of the import system, and
  the import and the lookup in `sys.modules` both use that answer. Only a
  target that is not a module is looked up there, so a scope whose
  `__spec__.parent` answers once and then raises imports a module as it
  did in 4.2.2. `__import__` gets a copy of the scope with `__package__`
  set to that answer, so a `builtins.__import__` hook still finds
  `__name__` and the other names of the importing module, as in 4.2.2.
  The copy hashes no key again: a `dict` is copied with the hashes that
  it stores, so a key that has nothing to do with the import and whose
  hash fails once it is stored no longer makes the import fail, as it did
  not in 4.2.2. A `dict` subclass is copied from its storage with every
  string key as the text that it stores and without the keys that are no
  string, so a hook finds no such key in the copy of a subclass scope
  (PR85-R10-IMPORT-02). The names that the import system reads,
  `__package__`, `__spec__`, `__name__` and `__path__`, come into that
  copy from the reads of the resolution and from lookups in the scope,
  never from a `str` subclass key copied to its stored text, so a key
  that stores `'__spec__'` under another hash, which the import system
  does not find, does not give a hook a spec (PR85-R11-IMPORT-SCOPE). A
  `__spec__` of `None` that the lookup finds stays in the copy as `None`,
  as a hook read it in 4.2.2 (PR85-R12-IMPORT-SPEC-NONE). In that copy `__spec__` is a view of the spec of the caller, where 4.2.2
  passed the scope itself: its `parent` is the parent of the spec as it was
  read once, because with `__package__` set the import system reads
  `__spec__.parent` again to compare the two, and every other attribute,
  such as `origin`, `loader` and `name`, is that of the spec, so a hook
  that reads them gets what 4.2.2 gave it. A `__package__` that differs
  from that parent gets the warning of the import system itself, with the
  category and the message of the running interpreter, as in 4.2.2:
  `DeprecationWarning` on Python 3.12 and later and `ImportWarning` before
  and on PyPy, so `-W error::DeprecationWarning` stops such an import on
  Python 3.12 and later. The view is not the spec, so a hook that compares it
  with the spec by identity, `isinstance` or `==` finds a difference. The test `test_import_global_looks_an_attribute_up_once` used a
  list as its target and now uses a module.

## 4.2.2 - 2026-11-13

- Format naive datetimes outside the platform's timestamp range in
  `format_time`, contributed by @ainuo-AI in PR #78. On Windows,
  `format_time(datetime.datetime(1960, 1, 2, 3, 4, 5))` now returns
  `'1960-01-02 03:04:05'` where 4.2.1 raised `OSError`. Naive dates that no
  platform can convert to a timestamp, such as `datetime.datetime.min`, now
  return their own date where 4.2.1 raised `ValueError` or returned
  `'9999-12-31 23:59:59.999999'`. `format_time(datetime.datetime.max)` is
  truncated to the precision like any other date and gives
  `'9999-12-31 23:59:59'`. Aware datetimes, `datetime` subclasses such as
  `pandas.NaT` and a precision that is not a usable `timedelta` still raise
  or return what they did in 4.2.1.
- The Sigstore bundles on the GitHub release are made by the repository's
  new `sign.yml` workflow (PR #79) instead of a personal login. The GPG
  signatures and `SHA256SUMS.asc` are signed with the same key as before.

## 4.2.1 - 2026-11-13

- Resolve relative names with two or more leading dots in `import_global`,
  contributed by @hakarrr in PR #77. From inside `spam.eggs`,
  `import_global('..bacon')` now imports `spam.bacon`, where 4.2.0 raised
  `ModuleNotFoundError` for every such name. A call that passed
  `exceptions=ImportError` and got that error back now imports the names
  into the global scope instead. A multi-dot name that does not resolve
  still raises `ModuleNotFoundError`, and an empty or dots-only name fails
  as it did in 4.2.0.

## 4.2.0 - 2026-11-05

- Deprecate batch sizes below 1 in `batcher`, and in `abatcher` without an
  interval, contributed by @tongwentao in PR #64. A `DeprecationWarning` is
  issued when iteration starts, before the source is consumed, and the
  results and errors stay as they were. A test suite that turns warnings
  into errors fails on such a size from this release on. These sizes will
  raise `ValueError` in 5.0. With an interval, `abatcher` keeps accepting
  `None` or a size below 1 as no size limit, without a warning.
- Accept a value that does not equal itself, such as `float('nan')`, when it
  is assigned back to its own slot of a `UniqueList` with
  `on_duplicate='raise'`, contributed by @ShahadatTest in PR #65. 4.1.4
  raised `ValueError: Duplicate value` for it, while any other value could
  already be assigned to its own slot.
- Import the lazy exports that a module's `__getattr__` serves for the names
  in its `__all__` with `import_global`, contributed by @ShahadatTest in
  PR #66. 4.1.4 skipped every name that `dir()` does not list. On Python
  3.13 and later, `import_global('typing')` now also imports
  `AsyncContextManager`, `ContextManager`, `ForwardRef`, `Match` and
  `Pattern`, as it already did on 3.10 to 3.12. A lazy export that fails to
  resolve is still skipped.
- Apply the key and value casts of a `LazyCastedDict` in `get`, as indexing
  already did, contributed by @ShahadatTest in PR #67. On an int-keyed
  dict, `d.get('3')` now finds the key stored as `3`, and `get` returns the
  cast value where 4.1.4 returned the raw stored value. A raw value that the
  value cast rejects now raises from `get` as it does from `d[k]`.
  `dict.get(d, k)` still reads the raw value.
- Annotate the `default` of `to_float` as `int | float`, contributed by
  @rupayon123 in PR #69. The documented `to_float('abc', default=0.0)` was a
  type error under mypy and pyright. A `# type: ignore` added for it is now
  reported as unused under `mypy --strict`.
- Keep `from python_utils.types import *` working on Python 3.15, contributed
  by @maoxor in PR #70. Python 3.15 removed `typing.ByteString` and
  `typing.no_type_check_decorator`, so the star import raised
  `AttributeError` there. Both names stay exported on 3.10 to 3.14, at their
  4.1.4 positions in `__all__`, and 3.15 joins the CI matrix and the
  classifiers.
- Choose the binary prefix of `scale_1024` from the exact integer threshold,
  contributed by @ShahadatTest in PR #71. 4.1.4 took the prefix from a
  logarithm, which rounded an integer just below a boundary up to it:
  `scale_1024(2**60 - 1, 9)` returned `(1.0, 6)` and `scale_1024(2**50 - 1, 9)`
  returned `(0.9999999999999991, 5)`, while `scale_1024(2**40 - 1, 9)` already
  returned `(1023.9999999990687, 3)`. Every power now behaves like the lower
  ones: `(1024.0, 5)` and `(1023.9999999999991, 4)`, so a progressbar2
  `DataSize` prints ``1024.0 PiB`` where 4.1.4 printed ``1.0 EiB`` for a
  value a few bytes below an exbibyte. Only ints take the exact comparison.
  Any other number goes through `float()` as before.
- Keep the return type of a custom `container` in `acontainer`, contributed
  by @ShahadatTest in PR #72. The overloads only typed `list`, `set` and
  `tuple`, so `await acontainer(source, frozenset)` was a type error under
  mypy and pyright and its result came back as `Any`, while the call already
  worked at runtime. A fourth overload types any factory that takes the
  collected items, so `frozenset[int]` and `deque[int]` are inferred now.
  Runtime behaviour is unchanged. A `# type: ignore` written for such a call
  is now reported as unused under `mypy --strict`, and a factory that does
  not return a collection, such as `sum`, is rejected with `type-var`
  instead of `call-overload`.

## 4.1.4 - 2026-10-21

- Build from the source distribution with `uv_build` 0.13 and later. The
  build requirement was `uv_build>=0.11,<0.13`, so a frontend other than uv,
  such as `python -m build` or a distribution package build, refused to
  build 4.1.3 once uv_build 0.13 was the installed version. The bound is
  now `<1`, contributed by @dvzrv in PR #61 and widened on top. uv itself
  was never stopped by the bound, since it builds with its bundled backend
  regardless.

## 4.1.3 - 2026-10-19

- Flush a nonempty `abatcher` batch when its interval expires instead of
  waiting a full interval again after each item, contributed by
  @harbinresearcher in PR #60. A source that stalls after a partial batch
  now yields that batch after one interval, where 4.1.2 took up to two. A
  source faster than the interval gets its batches cut at the deadline, so
  the item that arrives just after it opens the next batch instead of
  closing the current one. An item that arrives exactly at the deadline
  still joins the batch it was waiting on.

## 4.1.2 - 2026-10-13

- Count the time that passed across a daylight saving change in `timesince`
  for a timezone-aware datetime, contributed by @pralav-25 in PR #56 and
  completed in PR #58. Two datetimes that share a tzinfo subtract by wall
  clock, so an hour went missing or was counted twice around the change. A
  pendulum datetime in the future across such a change is no longer
  described as `-1 hours ago`.
- Raise the error of a tzinfo whose `utcoffset()` raises or returns
  something other than a `timedelta` from `timesince`, where 4.1.1 printed a
  wall-clock difference.

## 4.1.1 - 2026-10-11

- Split a short acronym from the word after it in `camel_to_underscore`, as
  the docstring describes, contributed by @pralav-25 in PR #57. `IPad`,
  `IOError` and `ABCd` now become `i_pad`, `io_error` and `ab_cd` instead of
  `ipad`, `ioerror` and `abcd`.
- Keep a plural acronym whole in `camel_to_underscore`, so `GetURLs` becomes
  `get_urls` instead of `get_ur_ls`. `IDs` and `UserIDs` still become `ids`
  and `user_ids`.

## 4.1.0 - 2026-10-02

- Keep `UniqueList` membership in sync when replacing an indexed item, and
  leave membership unchanged when the index is out of range, contributed by
  @shkyyy18 in PR #51.
- Keep `UniqueList` membership in sync for slice assignment, `extend`, `pop`,
  `remove`, `clear`, `+=` and `*=`, so `extend` and `+=` no longer add
  duplicates and removed values can be added again.
- Accept one-shot iterables in `UniqueList` slice assignment, allow a slice to
  reuse the values it replaces, and reject a slice that repeats a value.
- Make `copy.copy` and `copy.deepcopy` of a `UniqueList` return a working copy
  with its own membership.
- Leave `UniqueList` membership unchanged when `insert` fails, and answer `in`
  for an unhashable value the way a `list` does.
- Make `CastedDict` and `LazyCastedDict` load from `pickle` on every protocol,
  including pickles written by 4.0.1, and stop `copy.copy` and `copy.deepcopy`
  from casting the stored values a second time.
- Cast what `setdefault` and `|=` store in a `CastedDict` or `LazyCastedDict`.
  A `None` default is stored as it is.
- Cast the key of a `LazyCastedDict` once when it is stored. It was cast twice.
- Let keyword arguments win over the mapping in `update` and the constructor
  of the casted dicts, as `dict` does.
- Make `!=` the opposite of `==` for `SliceableDeque`, and compare unequal to a
  set when an item is unhashable.
- Remove the iterable of mappings from the `DictUpdateArgs` type alias. The
  code never accepted that shape.
- Log the traceback in `Logged.exception()`, and name the caller in every
  record of `Logged` instead of `logger.py`. Code that passed `stacklevel=2`
  to work around the wrong caller now points one frame too high.
- Stop `Logurud` from crashing on a message with a brace in it. A message
  without arguments is logged as written, so braces that were doubled to avoid
  the crash now show doubled.
- Keep the value of a class that combines `Logged` or `Logurud` with a type
  such as `int` or `str`.
- Use the whole match in `to_int` and `to_float` for a pattern without a
  group, and never return a negative power from `scale_1024`.
- Count every day once in `timesince`, describe a negative timedelta by its
  size, and accept a timezone-aware datetime.
- Keep an acronym whole before an underscore or a digit in
  `camel_to_underscore`, so `HTTP_OK` becomes `http_ok`.
- Let `import_global` import a nested module that nothing imported before.
- Cancel the pending item of `abatcher` when the consumer stops early. A
  source that is an async generator ends at that point, where a leaked task
  used to take its next item.
- Restart the interval of `abatcher` after a full batch, and accept an
  iterator whose `__anext__` returns a future.
- Accept a plain function as `on_timeout` in `aio_generator_timeout_detector`.
- Truncate `format_time` exactly for a precision below one second, and print
  the placeholder for `nan`.
- Limit the first sleep of `timeout_generator` and `aio_timeout_generator` to
  `maximum_interval`.
- Let `acount` count down to a `stop` with a negative step.
- Log a skipped call of `sample` through the logger of its module instead of
  the root logger, which installed a handler on it.
- Keep the name, docstring and signature of a function under `listify`, and
  leave the annotations of the wrapped function alone in `wraps_classmethod`.
- Return the value of `total_seconds()` from `timedelta_to_seconds` for a
  duration with a fraction.
- Correct docstrings that described something else than the code does, among
  them `to_str` returning `bytes` and the timeouts that read `0` as none.
- Run the timing tests on a fake clock, so they no longer depend on sleep
  accuracy, and ship `conftest.py` in the sdist.

## 4.0.1 - 2026-08-30

- Allow `uv_build` 0.12.x, contributed by @felixonmars in PR #49.
- Keep the `python_utils.types` export list unique.
- Delay newly published dependencies and development tools by 14 days before resolution.
