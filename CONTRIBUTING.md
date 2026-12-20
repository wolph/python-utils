# Contributing to python-utils

Bug reports, code and documentation contributions are welcome. You can help this
project also by using the development version and by reporting any bugs you might encounter

<!-- ppt-begin: reporting -->
## Reporting bugs

Search the [existing issues](https://github.com/wolph/python-utils/issues) first, then open
a [new issue](https://github.com/wolph/python-utils/issues/new/choose) with the bug report
form. It asks for a reproduction, the real output and your versions, because
those are needed to find the cause.

Report a vulnerability privately instead, as described in
[SECURITY.md](https://github.com/wolph/python-utils/blob/develop/SECURITY.md).
<!-- ppt-end: reporting -->

## Setting up

Fork [python-utils](https://github.com/wolph/python-utils) on GitHub and
install [uv](https://docs.astral.sh/uv/). Then clone your fork and create a
branch for your changes:

```bash
git clone git@github.com:<YOU>/python-utils.git
cd python-utils
git checkout -b my_awesome_branch
uv sync --all-extras
```

The git hooks run Ruff and codespell when you commit, and Ruff, mypy and the
tests when you push:

```bash
uv run lefthook install
```

## Running the tests

During development I recommend using pytest directly and installing the package in development mode.
`uv sync` has already done the installation, so you can run the tests with:

```bash
uv run pytest --no-cov
```

pytest doesn't run the linters or the type checkers. Run those with:

```bash
uv run --group tox tox -m check
```

Before you open a pull request, run the tests on every supported Python version
and build the documentation:

```bash
uv run --group tox tox -m test
uv run --group tox tox -e docs
```

tox skips a Python version that isn't available on your machine, and CI runs
all of them.

Make sure to add relevant tests and update documentation in order to get
your PRs merged. We strictly adhere to 100% code coverage. Some lines only run
on certain Python versions, so CI measures the coverage of all versions
combined and a run on a single version reports less than 100%.

<!-- ppt-begin: formatting -->
## Automatic formatting

You don't have to spend time on formatting. On a pull request the autofix.ci
app applies the fixes Ruff can make and commits them to your branch, also when
you work from a fork. What Ruff can't fix still fails the lint check and needs
your attention.

Apply the same fixes locally with:

```console
uvx --with tox-uv tox -e ruff-fix
```
<!-- ppt-end: formatting -->

<!-- ppt-begin: ai-use -->
## AI use

You can use AI tools, as long as you have read and understood every change you
submit and answer review questions yourself. Say in one sentence which tool you
used, what it did and what you checked. Pull requests and issues that an agent
submits on its own aren't accepted.

The full text is in
[AI_POLICY.md](https://github.com/wolph/python-utils/blob/develop/AI_POLICY.md).
<!-- ppt-end: ai-use -->

<!-- ppt-begin: pull-requests -->
## Pull requests

1. Create your branch from `develop` and open the pull request against
   `develop`.
2. Keep it to one change. For a new feature or a change in behaviour, open an
   issue first so the design can be discussed before you write the code.
3. Add tests, and update the documentation if the behaviour changes. A bug fix
   comes with a test that fails without the fix.
4. Run the tests locally and list the commands in the pull request.

If a question about your pull request stays open for 14 days, it closes
automatically. Leave a comment when you have time to continue, and it can be
reopened.
<!-- ppt-end: pull-requests -->
