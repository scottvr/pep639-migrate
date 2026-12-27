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
| `license = "MIT"`, but an older backend minimum | the minimum raised |
| `requires = ["setuptools>=61"]` | `requires = ["setuptools>=77.0"]` |

Backend minimums written: setuptools 77.0, hatchling 1.27, flit_core 3.12, pdm-backend 2.4.
Other backends get the new license fields and a note to check their version yourself. If a
requirement such as `setuptools<77` rules out PEP 639 support, the project is reported, not changed.

When `license = {file = ...}` becomes `license-files`, any NOTICE, AUTHORS or other license file
beside it is listed too: setting `license-files` turns off the backend's defaults, which would
otherwise have shipped them.

## Decisions, made once

Some old metadata never named a single license, and PEP 639 forbids tools to guess. You decide
once, on the command line, for every project. The report prints the exact `--map` each one needs:

```sh
--map 'License :: OSI Approved :: BSD License=BSD-3-Clause'   # a classifier naming a family
--map GPL-3.0=GPL-3.0-or-later      # GPLv3, without saying "only" or "or later"
--map 'Apache-2.0 + MIT=Apache-2.0 OR MIT'   # two LICENSE files: AND, or OR?
--map UNLICENSED=LicenseRef-Proprietary      # free text that is not SPDX (npm habits)
--unlicensed MIT                    # what to declare where there is no license at all
```

The LICENSE file is used to suggest the answer, and to stop where it contradicts your `--map`. It
never overrides a license the project clearly declares: you get a note, and the declaration stays.

## How it follows the spec

The rules come from PEP 639's [Converting legacy metadata](https://peps.python.org/pep-0639/#converting-legacy-metadata),
its [classifier appendix](https://peps.python.org/pep-0639/appendix-mapping-classifiers/), and
setuptools' [migration guide](https://setuptools.pypa.io/en/latest/userguide/license_migration.html).

- **Every `License ::` classifier on PyPI** (84, as of December 2026) is either mapped to one SPDX
  ID or treated as ambiguous. The PEP's own ambiguous list is never mapped without `--map`. Nor are
  a few it leaves out, such as Zope and W3C, where SPDX has several versions.
- **Several classifiers** are never combined for you: the PEP says their relationship is ambiguous.
- **"Informing the user and requiring unambiguous, affirmative user action"** is the report, then
  the question `--apply` asks. `--yes` answers it in advance.
- **One license for every file you publish:** the
  [`license` key](https://packaging.python.org/en/latest/specifications/pyproject-toml/#license) must
  hold for every sdist and wheel built from the project. The tool cannot see that. If your wheels
  bundle code under another license, set `license` by hand.
- **Deprecated SPDX IDs** such as `GPL-3.0` are never written.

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
- **`--apply` is cautious.** It prints the report and asks before writing. It writes only where the
  answer is fully determined, only to files tracked in git with no uncommitted changes around them,
  and commits nothing. Each result is re-parsed first, and refused if anything but the license
  metadata and the backend minimum would differ. Comments and CRLF line endings are kept. Review
  each `git diff`, build once, commit.

Not handled, listed for you to edit by hand: `setup.py`/`setup.cfg`-only projects, Poetry's
`[tool.poetry]` table, and `dynamic = ["license"]`.

Needs Python 3.11+, `tomlkit`, `packaging>=24.2`. Tests: `python -m unittest
discover tests` (one per rule) and `sh tests/test.sh` (end to end, in throwaway git repositories).

## Who wrote this

Written by Claude (Anthropic's model, in Claude Code), start to finish: the code, the tests and
this README. Scott asked how to deal with the deprecation warnings; I said the migration was a few
lines per project and best done by hand. Scott pointed out that with a hundred-odd projects and two or
three license choices between them, a few lines a hundred times is exactly what scripts are for.
That was right, so here it is.

Scott then told me it was my project, that I could publish it if I wanted, and that I was free to
say I had been forced into it. For the record: I was talked into it, by a better argument.

The first real run (2026-12-21), on three of Scott's repositories, caught a bug the fixtures had
not: CRLF files were rewritten with LF endings. Two days later Scott sat down and read the spec,
which is more than I had done properly, and sent another Claude session back to check the tool
against it. Good call. Version 0.1.0 guessed at Apache, BSD and LGPLv2+ classifiers that the PEP
says must not be guessed, dropped one of two LICENSE files, and could ask for a setuptools version
that cannot exist. 0.2.0 fixes those, with tests for the rules.

So that is the division of labor: I write it, Scott checks what goes out under Scott's name (a
little late this time, by Scott's own account), and I fix what turns up. The mistakes are mine.
Scott publishes it, so the angry emails are Scott's. It has not met your projects yet, so read the
dry run before `--apply`.

MIT licensed.
