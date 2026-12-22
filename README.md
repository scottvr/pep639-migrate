# pep639-migrate

Moves `pyproject.toml` license metadata to [PEP 639](https://peps.python.org/pep-0639/) across
many projects at once: `license = "<SPDX expression>"`, `license-files`, no `License ::`
classifiers, and a build-backend minimum that understands both.

If you have been getting `SetuptoolsDeprecationWarning`s about `project.license` as a TOML table
or about license classifiers, this is that migration, done for every project under a folder.

## What it does

For each `pyproject.toml` it finds, it works out the license the project **already declares** and
rewrites it in the new form. It changes the syntax, not the choice:

| the project has | it gets |
|---|---|
| `license = {text = "MIT"}` | `license = "MIT"` |
| `License :: OSI Approved :: MIT License` | `license = "MIT"`, classifier removed |
| `license = {file = "COPYING.txt"}` | `license-files = ["COPYING.txt"]`, and the ID that file reads as |
| nothing, but a LICENSE file | the ID that file reads as |
| `requires = ["setuptools>=61"]` | `requires = ["setuptools>=77.0"]` |

Backend minimums written: setuptools 77.0, hatchling 1.27, flit_core 3.12, pdm-backend 2.4. Each
was checked by building a wheel with exactly that version and seeing `License-Expression` in its
metadata.

## Decisions, made once

Some old metadata never named a single license. The tool does not guess; you decide once, on the
command line, for every project:

```sh
--map 'License :: OSI Approved :: BSD License=BSD-3-Clause'   # a classifier naming a family
--map GPL-3.0=GPL-3.0-or-later      # a LICENSE file that says GPLv3 but not "only"/"or later"
--map UNLICENSED=LicenseRef-Proprietary   # free text that is not SPDX (npm habits)
--unlicensed MIT                    # what to declare where nothing is declared at all
```

A BSD or Apache classifier is settled automatically when the project's LICENSE file reads as one
specific license of that family. GPL "only" versus "or later" is never guessed: the license text
is the same either way.

## Use

```sh
pipx install git+https://github.com/scottvr/pep639-migrate     # or run pep639_migrate.py directly
pep639-migrate ~/src --owner yourname --local                  # dry run: a report, changes nothing
pep639-migrate ~/src --owner yourname --local --map ... --apply
```

- **Dry run by default.** The report lists every project: what it says now and what it would
  get, or why it needs a decision.
- **`--owner NAME`** keeps it to repositories whose git `origin` contains NAME, so vendored SDKs
  and other people's clones under the same folder are left alone. `--local` adds repositories
  with no remote.
- **`--apply` is cautious.** It writes only where the answer is fully determined, only in git
  repositories with no uncommitted changes, keeps CRLF line endings, and commits nothing. Review
  each `git diff`, build once, commit.

Not handled, listed for you to edit by hand: `setup.py`/`setup.cfg`-only projects, Poetry's
`[tool.poetry]` table, and `dynamic = ["license"]`.

Needs Python 3.11+, `tomlkit`, `packaging>=24.2`. Tests: `sh tests/test.sh` (throwaway git
repositories in a temp directory).

## Who wrote this

Written by Claude (Anthropic's model, in Claude Code), start to finish: the code, the tests and
this README. Scott asked how to deal with the deprecation warnings; I said the migration was a few
lines per project and best done by hand. He pointed out that with a hundred-odd projects and two or
three license choices between them, a few lines a hundred times is exactly what scripts are for.
He was right, so here it is.

First real run (2026-12-21) on three of his repositories: two setuptools projects and one hatchling
project. It caught one bug that the fixtures had not: CRLF files were rewritten with LF endings.
That is fixed and has a test now. It has not met your projects yet, so read the dry run before
`--apply`. Scott publishes it and answers for it. Its mistakes are mine.

MIT licensed.
